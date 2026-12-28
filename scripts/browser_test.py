"""Run with python3 scripts/browser_test.py. Uses a local server, no public radio services."""
import io
from datetime import datetime, timezone, timedelta
import json
import os
import threading
import unittest
import wave
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def audio_fixture():
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", ""))
        stream.writeframes((b"\x30\x00" * 10 + b"\xd0\xff" * 10) * 400 * 40)
    return out.getvalue()


WAV = audio_fixture()
REMOTE = dict(stationuuid="test-1", name="Tokyo Beats", countrycode="JP",
              url_resolved="https://radio.example/test", tags="jazz", lastcheckok=1, geo_lat=35.6, geo_long=139.7)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, *args):
        pass


class RadioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}/"
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(executable_path=os.getenv("CHROMIUM") or None)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.errors = []
        self.requests = []
        self.media_requests = []
        self.failures = set()
        self.directory_fixture = self._testMethodName == "test_directory_freshness_and_manual_refresh"
        self.directory_outage = False
        self.page = self.browser.new_page(
            viewport=dict(width=1440, height=920),
            service_workers="allow" if self._testMethodName == "test_offline_shell" else "block"
        )
        self.page.set_default_timeout(5000)
        self.page.on("pageerror", lambda exc: self.errors.append(exc.stack))
        self.page.on("console", lambda msg: self.errors.append(msg.text) if msg.type=="error" and msg.text.startswith("Radio Studio ") else None)
        # No real broadcasters or metadata providers are contacted. Only the
        # exact local fixture server is passed through; external URLs are mocked.
        self.page.route("**/*", self.handle)
        if self.directory_fixture: self.page.clock.install()
        self.page.goto(self.base)
        self.js = self.page.evaluate
        self.wait = self.page.wait_for_function

    def tearDown(self):
        self.page.context.close()
        self.assertEqual(self.errors, [])

    def handle(self, route):
        req = route.request
        url = urlparse(req.url)
        if req.url.startswith(self.base):
            route.continue_()
            return
        self.requests.append(req.url)
        if req.resource_type == "media":
            self.media_requests.append(req.url)
            if url.hostname in self.failures:
                route.fulfill(status=404, body="no stream")
            else:
                route.fulfill(content_type="audio/wav", body=WAV)
        elif url.hostname == "api.radioparadise.com":
            route.fulfill(json=dict(artist="Singer", title="Song", cover="https://radio.example/cover.png"))
        elif url.hostname == "radio.example" and url.path == "/test":
            title = b"StreamTitle='Artist - Test';".ljust(32, b"\x00")
            route.fulfill(body=b"1234\x02" + title, headers={"icy-metaint": "4",
                          "Access-Control-Expose-Headers": "icy-metaint"})
        elif url.hostname == "nl1.api.radio-browser.info":
            query = parse_qs(url.query)
            if self.directory_fixture and self.directory_outage:
                route.abort()
            elif url.path.endswith("/countries"):
                route.fulfill(json=[dict(iso_3166_1="JP")])
            elif self.directory_fixture and url.path.endswith("/stations/search"):
                now = datetime.now(timezone.utc)
                fixtures = {
                    "Radio Paradise": dict(name="Radio Paradise", url_resolved="https://stream.radioparadise.com/mp3-192", lastcheckok=1),
                    "Радио Рекорд": dict(name="Радио Рекорд", url_resolved="https://radiorecord.hostingradio.ru/rr_main96.aacp", lastcheckok=0),
                    "FIP": dict(name="FIP", url_resolved="https://icecast.radiofrance.fr/fip-midfi.mp3", lastcheckok=1),
                    "Европа Плюс": dict(name="Европа Плюс", url_resolved="https://example.test/not-the-same-stream", lastcheckok=1),
                }
                name = query.get("name", [""])[0]
                if name in fixtures:
                    row = fixtures[name]
                    row.update(stationuuid="fixture-"+name, lastchecktime_iso8601=(now-timedelta(hours=72 if name=="FIP" else 1)).isoformat())
                    route.fulfill(json=[row])
                else:
                    route.fulfill(json=[dict(REMOTE, lastchecktime_iso8601=now.isoformat())])
            elif query.get("name") == ["Tokyo"] or query.get("countrycode") == ["JP"]:
                route.fulfill(json=[REMOTE])
            else:
                route.abort()
        else:
            route.abort()

    def test_directory_freshness_and_manual_refresh(self):
        p = self.page
        self.wait("directoryStatus(starterStations[0]).state === 'verified' && directoryStatus(starterStations[1]).state === 'unavailable' && directoryStatus(starterStations[2]).state === 'stale'")
        self.wait("JSON.parse(localStorage.getItem('radio-online:starter-checks-v1'))['local-europa']")
        self.assertEqual(self.js("starterStations.slice(0,4).map(s=>directoryStatus(s).state)"),
                         ["verified","unavailable","stale","unknown"])
        self.assertEqual(self.media_requests, [])
        self.assertIn("Каталог: доступна",p.locator(".station").first.inner_text())
        self.assertIn("Каталог: недоступна",p.locator(".station").nth(1).inner_text())
        self.assertIn("Каталог: устарело",p.locator(".station").nth(2).inner_text())
        self.assertIn("Каталог: нет проверки",p.locator(".station").nth(3).inner_text())
        self.assertTrue(p.locator("#catalogRefresh").is_visible())
        if os.getenv("CATALOG_SCREENSHOT"):
            p.locator(".directory").scroll_into_view_if_needed()
            p.evaluate("""() => {
                const title = document.getElementById('pageTitle');
                title.scrollIntoView({block:'start', behavior:'instant'});
                window.scrollBy(0,-100);
                const badge=document.createElement('small');
                badge.id='testSnapshotLabel';
                badge.textContent='ДЕМО · синтетические данные, не реальные проверки';
                badge.style.cssText='display:block;color:#ffca91;font-size:12px';
                document.querySelector('.catalog-status-text').prepend(badge);
            }""")
            p.screenshot(path=os.environ["CATALOG_SCREENSHOT"], animations="disabled")
            p.locator("#testSnapshotLabel").evaluate("el=>el.remove()")
        p.click("#advancedModeToggle")
        p.check("#verifiedOnly")
        names=p.locator("#stationList strong").all_text_contents()
        self.assertIn("Radio Paradise",names)
        self.assertIn("Tokyo Beats",names)
        self.assertNotIn("Радио Рекорд",names)
        self.assertNotIn("FIP",names)
        p.uncheck("#verifiedOnly")
        # No background media connections; local synthetic playback updates a separate badge.
        p.locator(".station-main").first.click()
        self.wait("player.state==='playing' && RadioExperience.status(starterStations[0])?.status==='ok'")
        self.assertIn("Эфир запускался",p.locator(".station").first.inner_text())
        self.assertIn("Каталог: доступна",p.locator(".station").first.inner_text())
        p.click("#playPauseBtn")
        # Explicit fallback switch prevents a failed attempt from tuning another station.
        p.click("#settingsBtn")
        p.uncheck("#autoFallback")
        p.click("#closeModal")
        self.failures.add("radiorecord.hostingradio.ru")
        p.locator(".station-main").nth(1).click()
        self.wait("player.state==='error'")
        self.assertEqual(self.js("player.current.stationuuid"),"local-record")
        self.assertIn("Сбой воспроизведения",p.locator(".station").nth(1).inner_text())
        # Preserve cached directory observations and actual local playback data during outage.
        self.directory_outage=True
        p.click("#catalogRefresh")
        self.wait("document.getElementById('statusLine').textContent.includes('копия от')")
        self.assertEqual(self.js("directoryStatus(starterStations[0]).state"),"verified")
        self.assertEqual(self.js("directoryStatus(starterStations[2]).state"),"stale")
        p.reload()
        self.wait("document.getElementById('statusLine').textContent.includes('копия от')")
        self.assertEqual(self.js("directoryStatus(starterStations[0]).state"),"verified")
        self.assertFalse(self.js("player.autoFallback"))
        # Bounded automatic metadata refresh while visible, not new playback.
        self.directory_outage=False
        hits=len(self.requests)
        media=len(self.media_requests)
        p.clock.fast_forward(901000)
        p.clock.run_for(500)
        self.wait("document.getElementById('statusLine').textContent.includes('получен')")
        self.assertGreater(len(self.requests),hits)
        self.assertEqual(len(self.media_requests),media)
        for width,height in [(1536,700),(390,844),(320,568)]:
            p.set_viewport_size(dict(width=width,height=height))
            self.assertTrue(p.locator("#catalogRefresh").is_visible())
            self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth+1"))

    def test_volume_preference_and_responsive_dock(self):
        p = self.page
        slider = p.locator("#volumeControl")
        mute = p.locator("#muteBtn")
        for width, height in [(1536, 864), (1024, 680), (900, 600), (760, 500), (390, 844), (320, 568)]:
            p.set_viewport_size(dict(width=width, height=height))
            for element in (slider, mute, p.locator("#playPauseBtn")):
                self.assertTrue(element.is_visible())
                box = element.bounding_box()
                self.assertGreaterEqual(box["x"], 0)
                self.assertLessEqual(box["x"] + box["width"], width + 1)
                self.assertLessEqual(box["y"] + box["height"], height + 1)
            self.assertTrue(self.js("""() => {
                const controls = [...document.querySelectorAll('.transport button, #volumeControl, #muteBtn')]
                  .filter(e=>e.getBoundingClientRect().width);
                return controls.every((a,i)=>controls.slice(i+1).every(b=>{
                    const r=a.getBoundingClientRect(),s=b.getBoundingClientRect();
                    return r.right<=s.left+.5||s.right<=r.left+.5||r.bottom<=s.top+.5||s.bottom<=r.top+.5;
                }));
            }"""))
        slider.focus()
        slider.press("Home")
        for _ in range(3):
            slider.press("ArrowRight")
        self.assertEqual(self.js("player.volume"), .03)
        self.assertEqual(p.inner_text("#volumeValue"), "3%")
        mute.click()
        self.assertEqual(mute.get_attribute("aria-pressed"), "true")
        self.assertEqual(self.js("player.state"), "idle")
        self.assertIsNone(self.js("player.audio || null"))
        p.reload()
        self.assertEqual(slider.input_value(), "3")
        self.assertEqual(mute.get_attribute("aria-pressed"), "true")
        self.assertEqual(self.js("player.state"), "idle")
        self.assertIsNone(self.js("player.audio || null"))
        self.assertEqual(self.media_requests, [])
        p.click("#expandPlayer")
        self.assertEqual(p.locator("#fullVolume").input_value(), "3")
        self.assertEqual(p.locator("#fullMute").get_attribute("aria-pressed"), "true")
        p.click("#closeModal")
        p.click("#playPauseBtn")
        self.wait("player.state === 'playing'")
        self.wait("Math.abs(player.audio.volume - .03) < .001")
        self.assertTrue(self.js("player.audio.muted"))
        mute.click()
        self.assertFalse(self.js("player.audio.muted"))
        p.click("#playPauseBtn")
        self.wait("player.state === 'paused'")
        slider.focus()
        slider.press("End")
        self.assertEqual(self.js("player.volume"), 1)
        self.assertIsNone(self.js("player.audio || null"))
        self.assertEqual(p.inner_text("#volumeValue"), "100%")
        p.click("#playPauseBtn")
        self.wait("player.state === 'playing'")
        self.wait("player.audio.volume > .999")
        p.click("#playPauseBtn")

    def test_first_visit_without_directory(self):
        p = self.page
        p.route("https://**/*", lambda route: route.abort())
        self.js("localStorage.clear()")
        p.reload()
        p.wait_for_selector("#retry")
        self.assertEqual(p.locator("#countrySelect option").count(), 13)
        p.select_option("#countrySelect", "FR")
        self.assertIn("FIP", p.inner_text("#stationList"))
        p.select_option("#countrySelect", "")
        p.locator(".station-main").first.click()
        self.wait("player.state === 'error'")
        self.assertEqual(self.js("player.failed.size"), 8)
        self.assertEqual(self.js("library.history"), [])

    def test_old_favorites_and_import(self):
        p = self.page
        self.js("s => localStorage.setItem('radio-online:favorite-stations', JSON.stringify([s]))", REMOTE)
        p.reload()
        p.click("#sidebar [data-view=favorites]")
        with p.expect_file_chooser() as picker:
            p.get_by_text("Импорт", exact=True).click()
        imported = [REMOTE, dict(name="FM", url="https://radio.example/fm"),
                    dict(name="Unsafe", url="javascript:alert(1)")]
        picker.value.set_files(dict(name="old.json", mimeType="application/json",
                                    buffer=json.dumps(imported).encode()))
        p.wait_for_selector("#stationList li:nth-child(2)")
        self.assertEqual(p.locator("#stationList strong").all_text_contents(), ["Tokyo Beats", "FM"])
        with p.expect_download() as downloaded:
            p.get_by_text("Экспорт", exact=True).click()
        data = json.loads(downloaded.value.path().read_text())
        self.assertEqual([s["name"] for s in data["stations"]], ["Tokyo Beats", "FM"])

    def test_fallback_player_tracks_and_history(self):
        p = self.page
        self.failures.add("radiorecord.hostingradio.ru")
        p.locator(".station-main").first.click()
        self.wait("player.audio?.currentTime > 0 && player.track?.title === 'Song'")
        self.assertIn("Singer", p.inner_text("#currentInfo"))
        self.assertTrue(p.locator("#cover img").count() == 1 or
                        self.js("player.track.cover.endsWith('/cover.png')"))
        p.click("#nextStation")
        self.wait("player.state === 'playing' && player.current.name === 'FIP'")
        self.assertEqual(self.js("library.history.map(s=>s.name)"), ["FIP", "Radio Paradise"])
        p.click("#prevStation")
        self.wait("player.state === 'playing' && player.current.name === 'Radio Paradise'")
        p.click("#playPauseBtn")
        self.assertEqual(self.js("player.state"), "paused")

    def test_global_search_map_and_icy(self):
        p = self.page
        p.fill("#searchInput", "Tokyo")
        p.get_by_text("Tokyo Beats", exact=True).first.click()
        self.wait("player.track?.title === 'Test'")
        self.assertIn("Artist", p.inner_text("#currentInfo"))
        self.assertTrue(any("name=Tokyo" in u and "countrycode" not in u for u in self.requests))
        p.click("#sidebar [data-view=map]")
        p.wait_for_selector("#world path[data-code=JP]")
        p.locator("#world path[data-code=JP]").dispatch_event("click")
        self.wait("visible[0]?.name === 'Tokyo Beats'")
        self.assertEqual(p.input_value("#countrySelect"), "JP")
        self.assertIn("Япония", p.inner_text("#countryLabel"))
        p.click("#zoomIn")
        self.assertGreater(self.js("$('world').clientWidth"), self.js("$('world').parentElement.clientWidth"))
        p.click("#zoomReset")
        self.assertEqual(self.js("$('world').style.width"), "100%")

    def test_station_map_and_listening_profiles(self):
        p = self.page
        p.click("#sidebar [data-view=map]")
        p.wait_for_selector("#world path[data-code=JP]")
        p.locator("#world path[data-code=JP]").dispatch_event("click")
        self.wait("visible[0]?.name === 'Tokyo Beats'")
        p.wait_for_selector("#world .station-pin")
        p.locator("#world .station-pin").first.dispatch_event("click")
        self.assertNotEqual(self.js("player.state"), "playing")
        p.click("#advancedModeToggle")
        p.on("dialog", lambda d: d.accept("Japan Jazz") if d.type == "prompt" else d.accept())
        p.click("#saveListeningProfile")
        p.select_option("#countrySelect", "")
        p.select_option("#profileSelect", "0")
        self.wait("document.getElementById('countrySelect').value === 'JP'")
        self.assertEqual(self.js("listeningProfiles[0].name"), "Japan Jazz")
        p.click("#deleteListeningProfile")
        self.assertEqual(self.js("listeningProfiles.length"),0)

    def test_library_and_sharing(self):
        p = self.page
        p.locator(".fav").first.click()
        p.select_option("#countrySelect", "FR")
        p.click("#sidebar [data-view=favorites]")
        self.assertEqual(p.locator("#stationList strong").all_text_contents(), ["Radio Paradise"])
        p.click(".station [data-action=more]")
        p.get_by_text("Добавить в очередь", exact=True).click()
        p.click("#sidebar [data-view=queue]")
        p.click(".station-main")
        self.wait("player.state === 'playing' && library.queue.length === 0")
        p.click("#addStation")
        p.fill("#customName", "<em>My Stream</em>")
        p.fill("#customUrl", "https://radio.example/local?x=1&y=2")
        p.click("#stationForm button")
        self.assertEqual(p.locator("#stationList em").count(), 0)
        p.click(".station [data-action=more]")
        p.get_by_text("Мои подборки", exact=True).click()
        p.click("#modalContent .menu-item")
        p.fill("#playlistName", "Вечер")
        p.click("#playlistForm button")
        p.reload()
        p.click("#playlists button")
        self.assertEqual(p.inner_text("#stationList strong"), "<em>My Stream</em>")
        p.click(".station [data-action=more]")
        p.get_by_text("Поделиться", exact=True).click()
        link = p.input_value("#shareUrl")
        p.click("#closeModal")
        p.goto(link)
        self.assertEqual(p.inner_text("#sharedHost"), "radio.example")
        self.assertFalse(self.js("player.active"))
        p.click("#openShared")
        self.wait("player.state === 'playing'")
        self.assertEqual(self.js("player.current.url_resolved"), "https://radio.example/local?x=1&y=2")

    def test_timers_and_reconnect(self):
        p = self.page
        p.clock.install()
        p.click("#scanBtn")
        self.wait("player.state === 'playing'")
        first = self.js("stationId(player.current)")
        p.clock.fast_forward(15500)
        self.wait("player.state === 'playing'")
        self.assertNotEqual(first, self.js("stationId(player.current)"))
        p.click("#stay")
        p.click("#travelBtn")
        self.wait("player.state === 'playing'")
        country = self.js("player.current.countrycode")
        p.clock.fast_forward(180500)
        self.wait("player.state === 'playing'")
        self.assertNotEqual(country, self.js("player.current.countrycode"))
        self.assertIn(":", p.inner_text("#heroText"))
        p.click("#stay")
        p.context.set_offline(True)
        self.wait("player.state === 'offline'")
        p.context.set_offline(False)
        self.wait("player.state === 'playing'")
        p.click("#timerBtn")
        p.get_by_text("15 мин", exact=True).click()
        p.clock.fast_forward(900500)
        self.wait("player.state === 'paused' && !player.sleepEnd")

    def test_layout_themes_and_filters(self):
        p = self.page
        p.click("#advancedModeToggle")
        p.select_option("#bitrateFilter", "192")
        self.assertTrue(self.js("visible.length>0 && visible.every(s=>s.bitrate>=192)"))
        p.click("#resetFilters")
        p.click("[data-preset=work]")
        self.assertIn("Groove Salad", p.inner_text("#stationList"))
        p.click("#settingsBtn")
        p.select_option("#themeSelect", "light")
        p.reload()
        self.assertEqual(self.js("document.documentElement.dataset.theme"), "light")
        for width in (320, 390, 768, 1024, 1280, 1920):
            p.set_viewport_size(dict(width=width, height=820))
            self.assertLessEqual(self.js("document.documentElement.scrollWidth"), width)
        p.set_viewport_size(dict(width=390, height=844))
        p.click("#menuBtn")
        p.get_by_role("button", name="Моё радио", exact=True).click()
        self.assertEqual(p.inner_text("#pageTitle"), "Моё радио")
        p.click(".tabs [data-view=search]")
        self.assertTrue(p.is_visible("#searchInput"))
        p.click("#expandPlayer")
        p.click("#fullPlay")
        self.wait("player.state === 'playing'")
        self.assertTrue(p.is_visible("#hostLine"))

    def test_live_map_and_listening_report(self):
        p = self.page
        p.click("#sidebar [data-view=map]")
        p.wait_for_selector("#nightLayer")
        self.assertTrue(p.locator("#nightLayer").get_attribute("d"))
        self.assertEqual(p.locator(".city-time").count(), len(self.js("Object.keys(destinations)")))
        p.uncheck("#daylightToggle")
        self.assertEqual(p.locator("#nightLayer").evaluate("(e)=>e.style.display"), "none")
        p.check("#daylightToggle")
        p.click("#sidebar [data-view=home]")
        p.locator(".station-main").first.click()
        self.wait("player.state==='playing'")
        self.wait("RadioExperience.exportStats().rows.some(r=>r.ms>=500)",timeout=7000)
        self.assertIn("Эфир запускался",p.locator(".station").first.inner_text())
        p.click("#wrappedBtn")
        self.assertIn("ПРОСЛУШАНО",p.inner_text("#modalContent"))
        p.click("#closeModal")
        p.click("#muteBtn")
        old=self.js("RadioExperience.exportStats().rows.reduce((n,r)=>n+r.ms,0)")
        p.wait_for_timeout(1200)
        self.assertLess(self.js("RadioExperience.exportStats().rows.reduce((n,r)=>n+r.ms,0)")-old,350)
        p.click("#muteBtn")
        p.click("#playPauseBtn")
        self.assertEqual(self.js("player.state"),"paused")

    def test_pro_player_and_full_backup(self):
        p=self.page
        # The audio fixture is synthetic. External URLs are intercepted, never fetched.
        station=self.js("starterStations[0].url_resolved")
        def cors_media(route):
            if route.request.resource_type=="media":
                route.fulfill(content_type="audio/wav", body=WAV, headers={"Access-Control-Allow-Origin":"*"})
            else: route.fallback()
        p.route(station,cors_media)
        p.locator(".station-main").first.click()
        self.wait("player.state==='playing'")
        p.click("#expandPlayer")
        p.click("#dspToggle")
        self.wait("player.state==='playing' && document.getElementById('dspStatus').textContent.includes('реальный спектр')",timeout=8000)
        p.locator("#eq-bass").fill("5")
        p.click("#eqReset")
        self.assertEqual(p.locator("#eq-bass").input_value(),"0")
        p.click("#theaterBtn")
        self.assertIn("theater",p.locator("#modal").get_attribute("class") or "")
        p.click("#closeModal")
        p.click("#currentFav")
        p.click("#fullBackupBtn")
        with p.expect_download() as downloaded:
            p.get_by_role("button",name="Скачать полную копию").click()
        data=json.loads(Path(downloaded.value.path()).read_text())
        self.assertEqual(data["format"],"radio-online-backup-v1")
        self.assertTrue(data["library"]["favorites"])
        self.assertTrue(data["stats"]["rows"])
        p.click("#closeModal")
        p.click("#fullBackupBtn")
        with p.expect_file_chooser() as picker:
            p.get_by_role("button",name="Импортировать и объединить").click()
        picker.value.set_files({"name":"backup.json","mimeType":"application/json","buffer":json.dumps(data).encode()})
        p.get_by_role("button",name="Импортировать и применить").click()
        p.wait_for_selector("#pageTitle")
        self.assertTrue(self.js("library.favorites.length"))

    def test_dsp_cors_fallback(self):
        p=self.page
        p.locator(".station-main").first.click()
        self.wait("player.state==='playing'")
        old=self.js("stationId(player.current)")
        url=self.js("player.current.url_resolved")
        def no_cors(route):
            if route.request.resource_type=="media" and route.request.headers.get("origin"):
                route.abort()
            else: route.fallback()
        p.route(url,no_cors)
        p.click("#expandPlayer")
        p.click("#dspToggle")
        try:
            self.wait("player.state==='playing' && document.getElementById('dspStatus').textContent.includes('Поток не поддерживает CORS')",timeout=8000)
        except Exception:
            print(self.js("({state:player.state, status:document.getElementById('dspStatus').textContent, audio:player.audio?.crossOrigin, id:stationId(player.current)})"))
            raise
        self.assertEqual(self.js("stationId(player.current)"),old)
        self.assertFalse(self.js("Boolean(player.audio.crossOrigin)"))

    def test_offline_shell(self):
        p = self.page
        self.wait("navigator.serviceWorker.controller !== null")
        p.locator(".fav").first.click()
        p.context.set_offline(True)
        p.reload()
        p.click("#sidebar [data-view=favorites]")
        self.assertEqual(p.inner_text("#stationList strong"), "Radio Paradise")
        p.click("#sidebar [data-view=map]")
        self.wait("document.querySelectorAll('#world path').length > 150")
        p.click("#studioBtn")
        p.locator(".studio-tab[data-studio-tab=receiver]").click()
        self.assertTrue(p.locator("#studioPanel").inner_text().strip())
        p.locator(".studio-tab[data-studio-tab=expeditions]").click()
        self.assertTrue(p.locator("#studioPanel").inner_text().strip())

    def test_studio_actions_with_synthetic_stream(self):
        p = self.page
        p.locator(".fav").first.click()
        p.click("#studioBtn")
        panel = p.locator("#studioPanel")
        def tab(key):
            p.locator(f".studio-tab[data-studio-tab={key}]").click()
        # Tuning scale is preview only; save/recall is explicit.
        panel.get_by_role("slider",name="Виртуальный индекс станции").fill("1")
        self.assertEqual(self.js("player.state"),"idle")
        selected = panel.locator(".rs-receiver-preview").inner_text()
        panel.get_by_role("button",name="Запомнить выбранную станцию в P1").click()
        self.assertIn(selected,panel.locator(".rs-receiver-recall").first.inner_text())
        self.assertEqual(self.js("player.state"),"idle")
        tab("schedule")
        panel.locator("input[type=time]").fill("09:00")
        panel.locator("select").select_option(index=1)
        panel.get_by_role("button",name="Добавить",exact=True).click()
        self.assertIn("09:00",panel.locator(".radio-schedule-list").inner_text())
        panel.get_by_role("button",name="Включить расписание",exact=True).click()
        self.assertEqual(self.js("player.state"),"idle")
        panel.get_by_role("button",name="Выключить расписание",exact=True).click()
        tab("diary")
        diary = panel.get_by_role("checkbox",name="Включить локальный музыкальный дневник")
        self.assertFalse(diary.is_checked())
        diary.check()
        tab("car")
        panel.get_by_role("button",name="Radio Paradise",exact=True).click()
        self.wait("player.state==='playing' && player.track?.title === 'Song'")
        tab("diagnostics")
        self.assertNotEqual(panel.locator("[data-diag-connect]").inner_text(),"—")
        tab("expeditions")
        self.wait("RadioExperience.exportStats().rows.some(r=>r.ms>0)",timeout=7000)
        self.wait("document.querySelector('.expedition-passport button[data-code=US]')")
        tab("diary")
        panel.get_by_role("button",name="В закладки: Song").click()
        with p.expect_download() as downloaded:
            panel.get_by_role("button",name="Экспорт JSON").click()
        entry=json.loads(downloaded.value.path().read_text())["entries"][0]
        self.assertEqual(entry["title"],"Song")
        self.assertEqual(entry["artist"],"Singer")
        self.assertTrue(entry["bookmarked"])
        self.assertEqual(set(entry),{"title","artist","at","bookmarked"})
        tab("car")
        panel.get_by_role("button",name="Отключить звук").click()
        self.assertTrue(self.js("player.muted"))
        panel.get_by_role("button",name="Пауза",exact=True).click()
        self.assertEqual(self.js("player.state"),"paused")
        p.click("#closeModal")
        p.reload()
        p.click("#studioBtn")
        self.assertIn(selected,panel.locator(".rs-receiver-recall").first.inner_text())
        tab("schedule")
        self.assertIn("09:00",panel.locator(".radio-schedule-list").inner_text())
        self.assertTrue(panel.get_by_role("button",name="Включить расписание",exact=True).is_visible())
        tab("diary")
        self.assertTrue(panel.get_by_role("button",name="Убрать закладку: Song").is_visible())

    def test_radio_studio_tabs_and_single_player(self):
        p = self.page
        old = self.js("JSON.stringify(library)")
        p.click("#studioBtn")
        self.assertEqual(p.locator(".studio-tab").count(), 6)
        for width, height in ((1440,920),(390,844),(320,640),(844,390)):
            p.set_viewport_size(dict(width=width,height=height))
            for key in ("receiver","expeditions","schedule","diary","diagnostics","car"):
                p.locator(f".studio-tab[data-studio-tab={key}]").click()
                self.assertEqual(p.locator("#studioPanel").get_attribute("data-studio-tab"),key)
                self.assertTrue(p.locator("#studioPanel").inner_text().strip(),key)
                self.assertLessEqual(self.js("$('modal').scrollWidth-$('modal').clientWidth"),2,(key,width))
                self.assertLessEqual(self.js("document.documentElement.scrollWidth"),width,(key,width))
        self.assertEqual(self.js("JSON.stringify(library)"),old)
        self.assertEqual(self.js("player.state"),"idle")
        p.keyboard.press("Escape")
        self.assertFalse(p.locator("#modal").is_visible())
        p.set_viewport_size(dict(width=390,height=844))
        p.click("#menuBtn")
        p.locator("#modalContent").get_by_role("button",name="Radio Studio",exact=True).click()
        self.assertTrue(p.locator("#studioPanel").is_visible())
        p.click("#closeModal")
        p.set_viewport_size(dict(width=1440,height=920))
        p.locator(".station-main").first.click()
        self.wait("player.state==='playing' && player.track?.title === 'Song'")
        self.js("window.fixtureAudio=player.audio")
        p.click("#studioBtn")
        for key in ("receiver","expeditions","schedule","diary","diagnostics","car"):
            p.locator(f".studio-tab[data-studio-tab={key}]").click()
            self.assertTrue(self.js("player.audio===window.fixtureAudio"),key)
        p.click("#closeModal")
        p.click("#playPauseBtn")
        self.assertEqual(self.js("player.state"),"paused")


if __name__ == "__main__":
    unittest.main(verbosity=2)

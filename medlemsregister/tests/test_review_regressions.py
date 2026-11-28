"""Regresjonar frå kodegjennomgangen 28. november 2026, berre fiktive data."""

import hashlib
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import app as module
import test_styre_auth as fixtures
from database import managed_db
from dokumentvising import render_document
from nettsidetekst import digest
from pobb_media import FILE, ROOT, SETTING, read_setting
from styremodul import source_bytes, load_board


class ReviewRegressionTests(unittest.TestCase):
    token = fixtures.BoardAuthTests.token

    def setUp(self):
        fixtures.BoardAuthTests.setUp(self)
        self.environment = patch.dict(
            os.environ,
            {
                "GITHUB_DOCUMENTS_TOKEN": "",
                "BYGDELISTA_STYRE_FILE": str(Path(self.tmp.name) / "styre.yml"),
            },
        )
        self.environment.start()
        fixtures.BoardAuthTests.login(self)

    def tearDown(self):
        self.environment.stop()
        fixtures.BoardAuthTests.tearDown(self)

    def post_upload(self, path, **values):
        response = self.client.post(path, **values)
        # Werkzeug legg store multipart-testkroppar i ei mellombels fil.
        response.request.environ["wsgi.input"].close()
        return response

    def test_gallery_accepts_upload_over_64_kib_and_keeps_file_limit(self):
        original = json.loads((ROOT / FILE).read_text())
        form = dict(
            csrf_token=self.token(),
            revision=digest(None),
            source_revision=digest(original),
            action="save",
            tekst="Fiktivt testbilete",
            position="1",
            media=(io.BytesIO(b"\xff\xd8\xff" + b"a" * 70000), "test.jpg"),
        )
        response = self.post_upload("/nettsida/pobb/galleri", data=form)
        self.assertEqual(response.status_code, 200)
        with managed_db(module.get_db) as db:
            saved = read_setting(db, SETTING)
        form.update(
            revision=digest(saved),
            media=(
                io.BytesIO(b"\xff\xd8\xff" + b"a" * (10 * 1024 * 1024)),
                "large.jpg",
            ),
        )
        self.assertEqual(
            self.post_upload("/nettsida/pobb/galleri", data=form).status_code, 400
        )

    def test_private_portrait_upload_and_document_use_private_route(self):
        response = self.post_upload(
            "/styret",
            data=dict(
                csrf_token=self.token(),
                year="2027",
                index="-1",
                revision=hashlib.sha256(source_bytes()).hexdigest(),
                name="Prøveperson",
                role="Testverv",
                portrait=(io.BytesIO(b"\xff\xd8\xff" + b"a" * 70000), "test.jpg"),
            ),
        )
        self.assertEqual(response.status_code, 302)
        filename = Path(load_board(2027)["people"][0]["bilete"]).name
        docs = module.app.extensions["annual_documents"]
        did = docs.create("arsmelding", 2027, 2028, "test")
        docs.update_report(did, 1, "test", "refresh_board")
        vid = docs.freeze(did, 2, "meeting", "", "test")
        response = self.client.get(f"/arsmote/utskrift/arsmelding/{vid}")
        private_url = "/arsmote/styrebilete/" + filename
        self.assertIn(f'src="{private_url}"', response.text)
        self.assertNotIn(
            "https://oslobygda.no/lutar/bilete/styret/" + filename, response.text
        )
        with self.client.get(private_url) as portrait:
            self.assertEqual(portrait.status_code, 200)
        with managed_db(module.get_db) as db:
            from arsdokument import public_payload

            payload = public_payload(
                db.execute(
                    "SELECT * FROM annual_versions WHERE id=?", (vid,)
                ).fetchone()
            )
        self.assertIn(
            "https://oslobygda.no/lutar/bilete/styret/" + filename,
            render_document(payload),
        )
        self.client.post("/logout", data={"csrf_token": self.token()})
        self.assertEqual(self.client.get(private_url).status_code, 302)

    def test_report_upload_reaches_its_own_validator_over_64_kib(self):
        service = module.app.extensions["vipps_reports"]
        with patch.object(
            service, "ingest", return_value={"new": 1, "known": 0}
        ) as ingest:
            response = self.post_upload(
                "/okonomi/vippsrapport",
                data=dict(
                    csrf_token=self.token(),
                    action="upload",
                    msn="test",
                    report=(io.BytesIO(b"a" * 70000), "report.csv"),
                ),
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(ingest.call_args.args[0]), 70000)
        response = self.post_upload(
            "/okonomi/vippsrapport",
            data=dict(
                csrf_token=self.token(),
                action="upload",
                msn="test",
                report=(io.BytesIO(b"a" * (3 * 1024 * 1024 + 1)), "report.csv"),
            ),
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("3 MiB", response.text)

    def test_long_username_is_preserved_and_oversized_input_is_rejected(self):
        email = "a" * 60 + "@" + "b" * 40 + ".example"
        with managed_db(module.get_db) as db:
            db.execute("UPDATE board_users SET username=?,last_step=-1", (email,))
        other = module.app.test_client()
        import pyotp

        response = other.post(
            "/login",
            data=dict(
                csrf_token=self.token(other),
                username=email,
                password="a sufficiently long test password",
                code=pyotp.TOTP(self.secret).now(),
            ),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(other.get("/api/members").status_code, 200)
        response = other.post(
            "/login",
            data=dict(
                csrf_token=self.token(other),
                username="a" * 255,
                password="invalid",
                code="000000",
            ),
        )
        self.assertEqual(response.status_code, 400)

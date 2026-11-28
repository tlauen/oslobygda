"""Tilgang, samtidige kall og faktisk appoppstart frå ein syntetisk backup."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import shutil
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

from werkzeug.datastructures import FileStorage

import app as module
from bilag import store_receipt
from database import managed_db
from kryptert_backup import encrypt_bundle, verified_archive
from okonomi_backup import create_bundle
from personvern import erase_member
import test_mi_side as portal_fixtures
import test_ny_innmelding as signup_fixtures
import test_styre_auth as board_fixtures


class IsolatedPortal(unittest.TestCase):
    setUp = portal_fixtures.PortalTests.setUp
    tearDown = portal_fixtures.PortalTests.tearDown
    token = portal_fixtures.PortalTests.token
    add_member = portal_fixtures.PortalTests.add_member
    auth = portal_fixtures.PortalTests.auth
    start = portal_fixtures.PortalTests.start
    finish = portal_fixtures.PortalTests.finish
    login = portal_fixtures.PortalTests.login

    def receipt(self):
        root = Path(self.tmp.name) / "bilag"
        payload = b"%PDF-1.4 FIKTIVT PRIVAT BILAG"
        identity = store_receipt(
            module.get_db,
            root,
            FileStorage(stream=BytesIO(payload), filename="fiktivt.pdf"),
            "styret",
        )
        return root, identity, payload


class AccessMatrixTests(IsolatedPortal):
    def test_direct_private_routes_deny_anonymous_and_member_allow_board(self):
        root, receipt, payload = self.receipt()
        anonymous = module.app.test_client()
        member = self.client
        self.login()
        board = module.app.test_client()
        self.assertEqual(
            board_fixtures.BoardAuthTests.login(self, client=board).status_code, 302
        )
        paths = [
            "/api/members",
            f"/api/members/{self.other}",
            f"/api/gdpr/export/{self.other}",
            "/api/export/excel",
            f"/okonomi/bilag/{receipt}",
            "/okonomi?year=2026",
            "/styret/nettsidepakke",
        ]
        with patch.dict(module.app.config, BILAG_DIR=str(root)):
            for path in paths:
                for role, client in [("utlogga", anonymous), ("medlem", member)]:
                    with self.subTest(path=path, role=role):
                        with client.get(
                            path, headers={"Accept": "application/json"}
                        ) as response:
                            self.assertIn(response.status_code, (302, 401, 403))
                            self.assertNotIn(b"second@example.org", response.data)
                            self.assertNotIn(payload, response.data)
                with self.subTest(path=path, role="styret"):
                    with board.get(path) as response:
                        self.assertEqual(response.status_code, 200)
                        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_member_cannot_change_another_member_even_with_valid_csrf(self):
        self.login()
        headers = {"X-CSRF-Token": self.token(), "Accept": "application/json"}
        for method, path, values in [
            ("PUT", f"/api/members/{self.other}", {"email": "stolen@example.org"}),
            ("DELETE", f"/api/members/{self.other}", {}),
            ("POST", f"/api/gdpr/delete/{self.other}", {}),
            ("POST", f"/api/members/{self.other}/payments", {"amount": "100"}),
        ]:
            with self.subTest(method=method, path=path):
                response = self.client.open(
                    path, method=method, json=values, headers=headers
                )
                self.assertIn(response.status_code, (401, 403))
        exported = self.client.get(f"/mi-side/last-ned?member_id={self.other}")
        self.assertEqual(exported.json["email"], "first@example.org")
        self.assertNotIn("second@example.org", exported.get_data(as_text=True))
        with managed_db(module.get_db) as db:
            self.assertEqual(
                db.execute(
                    "SELECT email FROM members WHERE id=?", (self.other,)
                ).fetchone()[0],
                "second@example.org",
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0
            )

    def test_revocation_removes_access_to_profile_and_download_immediately(self):
        self.login()
        with managed_db(module.get_db) as db:
            result, status = erase_member(db, self.mid)
        self.assertEqual(status, 200, result)
        for path in ("/mi-side", "/mi-side/last-ned"):
            self.assertEqual(self.client.get(path).status_code, 302)


class ConcurrentWriteTests(IsolatedPortal):
    fields = signup_fixtures.SignupTests.fields
    new = signup_fixtures.SignupTests.new
    service = signup_fixtures.SignupTests.service
    details = signup_fixtures.SignupTests.details

    def concurrently(self, action, count=4):
        barrier = Barrier(count)

        def run(_):
            barrier.wait(timeout=10)
            return action()

        with ThreadPoolExecutor(max_workers=count) as pool:
            return list(pool.map(run, range(count)))

    def test_double_click_posts_exactly_one_balanced_journal(self):
        ledger = module.app.extensions["ledger"]
        ledger.opening(2026, {}, "Test", "Fiktiv opning", "styret", "opening")
        fields = dict(
            kind="income",
            day="2026-06-01",
            amount="100",
            account="bank",
            category="membership",
            public_text="Test",
            evidence_note="Fiktivt",
        )
        results = self.concurrently(
            lambda: ledger.post(fields, "styret", "same-request")
        )
        self.assertEqual(len(set(results)), 1)
        with managed_db(module.get_db) as db:
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM ledger_journals WHERE request_key='same-request'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                db.execute(
                    "SELECT SUM(amount_ore) FROM ledger_lines WHERE journal_id=?",
                    (results[0],),
                ).fetchone()[0],
                0,
            )
        changed = {**fields, "amount": "200"}
        with self.assertRaises(ValueError):
            ledger.post(changed, "styret", "same-request")

    def test_concurrent_payment_callbacks_book_once(self):
        reference = self.new()
        provider = Mock()
        provider.get.return_value = self.details(reference, 10000)
        with patch("ny_innmelding.client_for", return_value=provider):
            self.concurrently(lambda: self.service.reconcile(reference))
        self.assertEqual(self.service.order(reference)["status"], "complete")
        provider.capture.assert_not_called()
        with managed_db(module.get_db) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 1
            )
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM members WHERE email='test@example.org'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])


class RestoredApplicationTests(IsolatedPortal):
    def test_encrypted_restore_starts_app_preserves_receipt_and_reapplies_deletion(
        self,
    ):
        root, receipt, payload = self.receipt()
        source = module.DB_PATH
        bundle = create_bundle(source, root, Path(self.tmp.name) / "copies")
        archive = Path(self.tmp.name) / "syntetisk.bygdebackup"
        password = "berre ei lang fiktiv testpassfrase"
        encrypt_bundle(bundle, archive, password)
        self.assertNotIn(b"first@example.org", archive.read_bytes())
        # Ei sletting etter backupdatoen må leggjast på att ved gjenoppretting.
        with managed_db(module.get_db) as db:
            self.assertEqual(erase_member(db, self.mid)[1], 200)
        restored = Path(self.tmp.name) / "restored"
        with verified_archive(archive, password) as verified:
            shutil.copytree(verified, restored)
        with (
            patch.object(module, "DB_PATH", restored / "database.db"),
            patch.dict(module.app.config, BILAG_DIR=str(restored / "bilag")),
        ):
            module.init_db()
            board = module.app.test_client()
            self.assertEqual(
                board_fixtures.BoardAuthTests.login(self, client=board).status_code, 302
            )
            with board.get(f"/okonomi/bilag/{receipt}") as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data, payload)
            with managed_db(module.get_db) as db:
                self.assertIsNotNone(
                    db.execute(
                        "SELECT 1 FROM members WHERE id=?", (self.mid,)
                    ).fetchone()
                )
                self.assertEqual(erase_member(db, self.mid)[1], 200)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            denied = module.app.test_client()
            self.start(client=denied)
            self.assertEqual(denied.get("/mi-side").status_code, 302)
            self.assertEqual(board.get(f"/api/gdpr/export/{self.mid}").status_code, 404)
        with managed_db(module.get_db) as db:
            self.assertIsNone(
                db.execute("SELECT 1 FROM members WHERE id=?", (self.mid,)).fetchone()
            )
            self.assertIsNotNone(
                db.execute("SELECT 1 FROM members WHERE id=?", (self.other,)).fetchone()
            )

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory

from backup_rotasjon import candidates
from kryptert_backup import encrypt_bundle
from proton_rotasjon import notify_monthly, rotate
import test_proton_backup as existing
from proton_backup import perform, ProtonBackupError


class PolicyTests(unittest.TestCase):
    def test_daily_weekly_boundary_and_two_newest(self):
        now = datetime(2026, 11, 25, 12, tzinfo=timezone.utc)
        records = [(str(day), now - timedelta(days=day)) for day in range(110)]
        deleted = candidates(records, now)
        self.assertFalse(set(map(str, range(30))) & set(deleted))
        self.assertTrue(set(map(str, range(90, 110))) <= set(deleted))
        self.assertLessEqual(
            len([name for name, _ in records if name not in deleted]), 41
        )
        self.assertEqual(
            candidates(
                [
                    ("one", now - timedelta(days=100)),
                    ("two", now - timedelta(days=101)),
                ],
                now,
            ),
            [],
        )

    def test_future_and_timezone(self):
        now = datetime(2026, 11, 25, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            candidates(
                [("a", now), ("b", now), ("future", now + timedelta(days=1))], now
            )


class MonthlyNoticeTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "rotation.json"
        self.history = {}
        self.sender = Mock()
        self.report = {"trash_pending": ["old.bygdebackup"], "warnings": []}

    def notice(self, date):
        notify_monthly(
            self.history,
            self.path,
            self.report,
            datetime.fromisoformat(date).replace(tzinfo=timezone.utc),
            self.sender,
        )

    def test_collects_new_files_until_next_month_including_year_boundary(self):
        self.notice("2026-12-01")
        self.report["trash_pending"].append("new.bygdebackup")
        self.notice("2026-12-02")
        self.notice("2026-12-31")
        self.sender.assert_called_once()
        self.assertEqual(self.history["notified_trash"], ["old.bygdebackup"])
        self.notice("2027-01-01")
        self.assertEqual(self.sender.call_count, 2)
        self.assertEqual(self.history["notified_trash"], self.report["trash_pending"])
        self.assertIn("2027-01-08", self.sender.call_args.args[0].get_content())

    def test_upgrade_does_not_send_another_notice_this_month(self):
        self.history["completed_day"] = "2026-11-27"
        self.notice("2026-11-28")
        self.sender.assert_not_called()
        self.notice("2026-12-01")
        self.sender.assert_called_once()

    def test_uncertain_delivery_is_not_retried_in_same_month(self):
        self.sender.side_effect = RuntimeError("smtp")
        with self.assertRaises(RuntimeError):
            self.notice("2026-11-01")
        self.history = json.loads(self.path.read_text())
        self.notice("2026-11-02")
        self.sender.assert_called_once()
        self.assertNotIn("notified_trash", self.history)

    def test_warning_only_is_monthly_and_no_work_sends_nothing(self):
        self.report["trash_pending"] = []
        self.notice("2026-11-01")
        self.sender.assert_not_called()
        self.report["warnings"] = ["Ukjend fil vart ikkje rørt"]
        self.notice("2026-11-02")
        self.notice("2026-11-03")
        self.sender.assert_called_once()

    def test_acknowledgement_preserves_files_added_after_notice(self):
        self.notice("2026-11-01")
        self.history["trash_pending"] = ["old.bygdebackup", "new.bygdebackup"]
        self.path.write_text(json.dumps(self.history))
        rotate({"export_directory": self.temp.name}, acknowledge=True)
        history = json.loads(self.path.read_text())
        self.assertEqual(history["trash_pending"], ["new.bygdebackup"])
        rotate({"export_directory": self.temp.name}, acknowledge=True)
        self.assertEqual(
            json.loads(self.path.read_text())["trash_pending"], ["new.bygdebackup"]
        )

    def test_legacy_acknowledgement_requires_a_new_overview(self):
        self.path.write_text(json.dumps({"trash_pending": ["old.bygdebackup"]}))
        with self.assertRaises(ProtonBackupError):
            rotate({"export_directory": self.temp.name}, acknowledge=True)
        self.assertEqual(
            json.loads(self.path.read_text())["trash_pending"], ["old.bygdebackup"]
        )


class RotationTests(unittest.TestCase):
    setUp = existing.ProtonBackupTests.setUp
    tearDown = existing.ProtonBackupTests.tearDown

    def ready(self):
        perform(self.settings, self.client)
        self.client.list_files = lambda remote: [
            {"Path": name.split("/")[-1], "IsDir": False} for name in self.client.files
        ]
        self.client.trash_file = Mock(
            side_effect=lambda name: self.client.files.pop(name)
        )

    def old_archive(self, days, index):
        manifest = self.bundle / "manifest.json"
        original = manifest.read_bytes()
        data = json.loads(original)
        data["created_at"] = (
            datetime.now(timezone.utc) - timedelta(days=days)
        ).isoformat()
        manifest.write_text(json.dumps(data))
        path = (
            self.root
            / "exports"
            / f"okonomi-20200101T000000000000Z-{index:032x}.bygdebackup"
        )
        try:
            encrypt_bundle(
                self.bundle, path, Path(self.settings["key_file"]).read_text()
            )
        finally:
            manifest.write_bytes(original)
        self.client.files[self.settings["remote"] + "/" + path.name] = path.read_bytes()
        return path

    def test_preview_no_deletion_then_apply_and_mail(self):
        self.ready()
        self.old_archive(10, 1)
        old = self.old_archive(100, 2)
        sender = Mock()
        report = rotate(self.settings, client=self.client)
        self.assertIn(old.name, report["remote_delete"])
        self.assertTrue(old.exists())
        self.client.trash_file.assert_not_called()
        self.assertFalse((self.root / "exports/rotation.json").exists())
        report = rotate(self.settings, client=self.client, apply=True, sender=sender)
        self.assertFalse(old.exists())
        self.assertIn(old.name, report["trash_pending"])
        sender.assert_called_once()
        self.assertEqual(
            rotate(self.settings, client=self.client, apply=True)["status"],
            "already_rotated",
        )
        rotate(self.settings, client=self.client, acknowledge=True)
        self.assertEqual(
            json.loads((self.root / "exports/rotation.json").read_text())[
                "trash_pending"
            ],
            [],
        )

    def test_corrupt_remote_prevents_all_deletions(self):
        self.ready()
        self.old_archive(10, 1)
        old = self.old_archive(100, 2)
        self.client.corrupt = True
        with self.assertRaises(ValueError):
            rotate(self.settings, client=self.client, apply=True)
        self.assertTrue(old.exists())
        self.client.trash_file.assert_not_called()

    def test_missing_current_stops_and_unknown_names_are_preserved(self):
        self.ready()
        self.client.files[self.settings["remote"] + "/unrelated.bygdebackup"] = (
            b"private"
        )
        report = rotate(self.settings, client=self.client)
        self.assertTrue(report["warnings"])
        state = json.loads((self.root / "exports/status.json").read_text())
        del self.client.files[state["identity"]["remote_file"]]
        with self.assertRaises(ProtonBackupError):
            rotate(self.settings, client=self.client, apply=True)
        self.client.trash_file.assert_not_called()

    def test_export_without_verified_remote_copy_is_not_deleted(self):
        self.ready()
        self.old_archive(10, 1)
        orphan = self.old_archive(100, 2)
        del self.client.files[self.settings["remote"] + "/" + orphan.name]
        sender = Mock()
        report = rotate(self.settings, client=self.client, apply=True, sender=sender)
        self.assertTrue(orphan.exists())
        self.assertNotIn(orphan.name, report["local_delete"])
        self.assertTrue(report["warnings"])
        sender.assert_called_once()

    def test_failed_notice_preserves_pending_trash_list(self):
        self.ready()
        self.old_archive(10, 1)
        old = self.old_archive(100, 2)
        with self.assertRaises(RuntimeError):
            rotate(
                self.settings,
                client=self.client,
                apply=True,
                sender=Mock(side_effect=RuntimeError("smtp")),
            )
        history = json.loads((self.root / "exports/rotation.json").read_text())
        self.assertIn(old.name, history["trash_pending"])
        self.assertNotIn("completed_day", history)

    def test_interruption_after_remote_move_keeps_file_in_next_overview(self):
        self.ready()
        self.old_archive(10, 1)
        old = self.old_archive(100, 2)

        def interrupted_move(name):
            self.client.files.pop(name)
            raise KeyboardInterrupt("Simulert prosessavbrot etter Proton-flytting")

        self.client.trash_file.side_effect = interrupted_move
        with self.assertRaises(KeyboardInterrupt):
            rotate(self.settings, client=self.client, apply=True, sender=Mock())
        history = json.loads((self.root / "exports/rotation.json").read_text())
        self.assertIn(old.name, history["trash_pending"])
        self.assertTrue(old.exists())
        sender = Mock()
        report = rotate(self.settings, client=self.client, apply=True, sender=sender)
        self.assertIn(old.name, report["trash_pending"])
        self.assertIn(old.name, sender.call_args.args[0].get_content())
        # Den lokale eksporten blir bevart når Proton-motparten alt er flytta.
        self.assertTrue(old.exists())

    def test_interruption_after_mail_does_not_resend_or_lose_pending(self):
        from proton_backup import write_state

        self.ready()
        self.old_archive(10, 1)
        old = self.old_archive(100, 2)
        sender = Mock()

        def interrupted_state(path, value):
            if "notice_sent_at" in value:
                raise OSError("Simulert diskfeil etter SMTP")
            write_state(path, value)

        with patch("proton_rotasjon.write_state", side_effect=interrupted_state):
            with self.assertRaises(OSError):
                rotate(self.settings, client=self.client, apply=True, sender=sender)
        report = rotate(self.settings, client=self.client, apply=True, sender=sender)
        sender.assert_called_once()
        self.assertIn(old.name, report["trash_pending"])
        with self.assertRaises(ProtonBackupError):
            rotate(self.settings, acknowledge=True)

    def test_remote_replacement_between_verification_and_move_is_not_deleted(self):
        self.ready()
        self.old_archive(10, 1)
        old = self.old_archive(100, 2)
        download = self.client.download
        checked = 0

        def changed_download(source, destination):
            nonlocal checked
            download(source, destination)
            if source.endswith("/" + old.name):
                checked += 1
                if checked == 2:
                    Path(destination).write_bytes(b"endra fjernfil")

        self.client.download = changed_download
        with self.assertRaises(ProtonBackupError):
            rotate(self.settings, client=self.client, apply=True, sender=Mock())
        self.client.trash_file.assert_not_called()
        self.assertTrue(old.exists())

    def test_overlapping_rotation_stops_before_remote_access(self):
        import fcntl

        self.ready()
        with (self.root / "exports/.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(self.client, "list_files") as listing:
                with self.assertRaises(ProtonBackupError):
                    rotate(self.settings, client=self.client, apply=True, sender=Mock())
                listing.assert_not_called()

    def test_local_bundle_policy_uses_manifest_dates(self):
        from okonomi_backup import create_bundle
        import shutil

        manifest = json.loads((self.bundle / "manifest.json").read_text())
        for days in (10, 40, 100):
            dest = self.root / "backups" / f"okonomi-20200101T000000000000Z-{days:032x}"
            shutil.copytree(self.bundle, dest)
            manifest["created_at"] = (
                datetime.now(timezone.utc) - timedelta(days=days)
            ).isoformat()
            (dest / "manifest.json").write_text(json.dumps(manifest))
        create_bundle(
            self.root / "source.db", self.root / "receipts", self.root / "backups"
        )
        self.assertFalse(
            (
                self.root / "backups" / f"okonomi-20200101T000000000000Z-{100:032x}"
            ).exists()
        )
        self.assertTrue(
            (
                self.root / "backups" / f"okonomi-20200101T000000000000Z-{40:032x}"
            ).exists()
        )

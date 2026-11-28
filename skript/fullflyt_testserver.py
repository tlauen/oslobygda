"""Mellombels Flask-app for nettlesartest; berre syntetiske data og lokal trafikk."""

import json
from datetime import date
import os
from pathlib import Path
import secrets
import signal
import socket
import sys
from unittest.mock import Mock, patch

os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ["MEDLEMSREGISTER_DB_KEY"] = ""
root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "medlemsregister"), str(root / "medlemsregister/tests")]

import pyotp
from flask import abort, jsonify, request
from werkzeug.serving import make_server

import app as module
from database import managed_db
from test_utvida_tryggleik import IsolatedPortal
import test_ny_innmelding as signup_fixtures


def main():
    calendar = patch("kontingent.today", return_value=date(2026, 11, 28))
    calendar.start()
    fixture = IsolatedPortal("runTest")
    fixture.setUp()
    capability = secrets.token_urlsafe(32)
    provider = Mock()
    provider.get.side_effect = lambda reference: signup_fixtures.SignupTests.details(
        fixture, reference, 10000
    )
    module.app.extensions["ledger"].opening(
        2026, {"bank": "1000"}, "Test", "Fiktiv opning", "styret", "opening"
    )
    server = make_server("127.0.0.1", 0, module.app, threaded=True)
    origin = f"http://127.0.0.1:{server.server_port}"
    provider.create.return_value = {"redirectUrl": "https://vipps.example.test/payment"}

    @module.app.get("/__test/payment")
    def fake_payment():
        return "Simulert betaling; ingen kontakt med Vipps."

    @module.app.get("/__test/state")
    def state():
        if request.headers.get("X-Test-Capability") != capability:
            abort(404)
        module.app.extensions["auth_mail"].process()
        codes = {
            call.args[2] if len(call.args) > 2 else "login": call.args[1]
            for call in fixture.mail.call_args_list
        }
        with managed_db(module.get_db) as db:
            return jsonify(
                codes=codes,
                board_code=pyotp.TOTP(fixture.secret).now(),
                payments=db.execute("SELECT COUNT(*) FROM payments").fetchone()[0],
                journals=db.execute(
                    "SELECT COUNT(*) FROM ledger_journals WHERE public_text='Fullflyt test'"
                ).fetchone()[0],
                new_members=db.execute(
                    "SELECT COUNT(*) FROM members WHERE email='browser@example.test'"
                ).fetchone()[0],
                provider_creates=provider.create.call_count,
            )

    original_connect = socket.socket.connect

    def local_only(connection, address):
        if not isinstance(address, tuple) or address[0] not in ("127.0.0.1", "::1"):
            raise RuntimeError(
                "Nettlesartesten tillèt berre lokale nettverkstilkoplingar"
            )
        return original_connect(connection, address)

    def stop(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        with (
            patch("socket.socket.connect", local_only),
            patch("ny_innmelding.client_for", return_value=provider),
            patch("ny_innmelding.credentials", return_value={"VIPPS_MSN": "123456"}),
            patch.object(
                module.app.extensions["signup_service"], "newsletter", return_value=True
            ),
        ):
            print(json.dumps({"origin": origin, "capability": capability}), flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        fixture.tearDown()
        calendar.stop()


if __name__ == "__main__":
    main()

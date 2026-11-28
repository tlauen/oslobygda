"""Prøv utval og kvitteringar utan å sende noko til eksterne nettsider."""

from datetime import date
import unittest

import publiser_nye_tilskipingar_til_folkarr_aktivioslo as publisher


class TextLocator:
    def __init__(self, texts):
        self.texts = texts

    @property
    def first(self):
        return self

    def all_text_contents(self):
        return self.texts

    def wait_for(self, **kwargs):
        if not self.texts:
            raise TimeoutError("Inga kvittering")

    def inner_text(self):
        return self.texts[0]


class TextPage:
    def __init__(self, *texts):
        self.texts = texts

    def get_by_text(self, pattern):
        return TextLocator([text for text in self.texts if pattern.search(text)])


class ExternalPublicationTests(unittest.TestCase):
    def test_cancelled_events_are_not_selected(self):
        base = dict(uid="pobb-test", dato="2027-01-20", tittel="Testpøbb")
        events = [
            publisher.Event.from_dict(dict(base, avlyst=True)),
            publisher.Event.from_dict(dict(base, uid="legacy", tittel="Pøbb AVLYST")),
            publisher.Event.from_dict(dict(base, uid="active")),
        ]
        selected = publisher._iter_new_events(
            events, {"folkarr": {}}, "folkarr", None, min_dato=date(2027, 1, 1)
        )
        self.assertEqual([event.uid for event in selected], ["active"])

    def test_button_error_and_generic_thanks_are_not_a_receipt(self):
        page = TextPage("Send inn", "Takk for besøket", "Du må fylle ut dato")
        self.assertFalse(publisher._wait_for_success(page, set()))

    def test_only_a_new_explicit_confirmation_is_accepted(self):
        page = TextPage("Takk for din registrering")
        self.assertTrue(publisher._wait_for_success(page, set()))
        previous = publisher._confirmation_texts(page)
        self.assertFalse(publisher._wait_for_success(page, previous))
        self.assertTrue(
            publisher._wait_for_success(TextPage("Arrangementet er mottatt"), set())
        )

    def test_uncertain_attempt_is_not_automatically_submitted_again(self):
        event = publisher.Event.from_dict(dict(uid="pobb-test", dato="2027-01-20"))
        state = {"folkarr": {event.uid: {"status": "uncertain"}}}
        self.assertEqual(
            publisher._iter_new_events(
                [event], state, "folkarr", None, min_dato=date(2027, 1, 1)
            ),
            [],
        )

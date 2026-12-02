"""Letterhead address block per centre (client 2026-12-02): fee receipts
and the Fee Payment Schedule print the student's campus address, phone
and GSTIN when the campus has an address on file, and the institute's
corporate block otherwise."""

from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.common.pdf_theme import letterhead_lines

INSTITUTE = SimpleNamespace(
    letterhead_title="Corporate Center",
    address="#40, Swan house, 4th cross,\nResidency Road, Bangalore-560025",
    phone="+91 99019 99903", email="jdfashion@jdindia.com",
    gstin="29AAEPD3991M2Z8",
)


class LetterheadLinesTests(SimpleTestCase):

    def test_no_campus_prints_the_corporate_block(self):
        self.assertEqual(letterhead_lines(INSTITUTE), [
            "Corporate Center",
            "#40, Swan house, 4th cross,", "Residency Road, Bangalore-560025",
            "M: +91 99019 99903", "E: jdfashion@jdindia.com",
            "GSTIN: 29AAEPD3991M2Z8",
        ])

    def test_campus_without_address_falls_back_to_the_corporate_block(self):
        campus = SimpleNamespace(address="", phone="0832 111", gstin="30X")
        self.assertEqual(letterhead_lines(INSTITUTE, campus),
                         letterhead_lines(INSTITUTE))

    def test_campus_address_replaces_corporate_address_phone_and_gstin(self):
        campus = SimpleNamespace(
            address="Plot 12, Patto Plaza,\nPanaji, Goa - 403001",
            phone="0832 242 0000", gstin="30AAATJ5101D1ZL",
        )
        self.assertEqual(letterhead_lines(INSTITUTE, campus), [
            "Plot 12, Patto Plaza,", "Panaji, Goa - 403001",
            "M: 0832 242 0000", "E: jdfashion@jdindia.com",
            "GSTIN: 30AAATJ5101D1ZL",
        ])

    def test_campus_without_phone_or_gstin_keeps_the_institute_ones(self):
        campus = SimpleNamespace(address="Edward House, Brigade Road",
                                 phone="", gstin="")
        self.assertEqual(letterhead_lines(INSTITUTE, campus), [
            "Edward House, Brigade Road",
            "M: +91 99019 99903", "E: jdfashion@jdindia.com",
            "GSTIN: 29AAEPD3991M2Z8",
        ])

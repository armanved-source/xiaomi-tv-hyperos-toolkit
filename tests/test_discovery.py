"""Unit tests for LAN UPnP discovery parsing and CIDR bounds."""

from __future__ import annotations

import unittest

from xiaomi_tv_toolkit.discovery import parse_upnp_description, scan_subnet


class DiscoveryTests(unittest.TestCase):
    def test_parse_xiaomi_hyperdlna_xml(self) -> None:
        xml = (
            "<root><device>"
            "<friendlyName>小米电视S Pro 98 Mini LED 2026</friendlyName>"
            "<manufacturer>Xiaomi</manufacturer>"
            "<modelName>finch</modelName>"
            "<modelDescription>hyperDLNA</modelDescription>"
            "</device></root>"
        )
        friendly, manufacturer, model = parse_upnp_description(xml)
        self.assertEqual(friendly, "小米电视S Pro 98 Mini LED 2026")
        self.assertEqual(manufacturer, "Xiaomi")
        self.assertEqual(model, "finch")

    def test_parse_empty_xml(self) -> None:
        self.assertEqual(parse_upnp_description("<html>500</html>"), ("", "", ""))

    def test_scan_subnet_rejects_ipv6_and_huge_cidr(self) -> None:
        with self.assertRaises(ValueError):
            scan_subnet("fe80::/64")
        with self.assertRaises(ValueError):
            scan_subnet("10.0.0.0/8")


if __name__ == "__main__":
    unittest.main()

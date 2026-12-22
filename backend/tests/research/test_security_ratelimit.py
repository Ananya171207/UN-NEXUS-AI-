import asyncio
import unittest

from research.utils.rate_limit import SlidingWindowLimiter
from research.utils.security import UnsafeUrlError, assert_public_url, is_public_ip


class PublicIpTests(unittest.TestCase):
    def test_ranges(self):
        for ip in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "169.254.169.254", "::1", "fe80::1", "::ffff:127.0.0.1", "0.0.0.0", "224.0.0.1"):
            self.assertFalse(is_public_ip(ip), ip)
        for ip in ("8.8.8.8", "2606:4700:4700::1111"):
            self.assertTrue(is_public_ip(ip), ip)
        self.assertFalse(is_public_ip("not-an-ip"))


class UrlGuardTests(unittest.TestCase):
    def check(self, url, **kw):
        return asyncio.run(assert_public_url(url, **kw))

    def test_rejects_unsafe_urls(self):
        for url in (
            "http://www.un.org/page", "ftp://www.un.org/", "https://user:pw@www.un.org/", "https://www.un.org:8443/",
            "https://127.0.0.1/", "https://[::1]/", "https://169.254.169.254/latest/meta-data", "https:///nohost", "file:///etc/passwd",
        ):
            with self.assertRaises(UnsafeUrlError, msg=url):
                self.check(url)

    def test_literal_public_ip_ok_and_dns_skip(self):
        self.check("https://8.8.8.8/")
        self.check("https://www.un.org/page", skip_dns_checks=True)
        with self.assertRaises(UnsafeUrlError):
            self.check("http://www.un.org/", skip_dns_checks=True)  # scheme still enforced


class RateLimiterTests(unittest.TestCase):
    def test_window(self):
        now = [100.0]
        limiter = SlidingWindowLimiter(2, 60, clock=lambda: now[0])
        self.assertEqual(limiter.check("a"), (True, 0))
        self.assertEqual(limiter.check("a"), (True, 0))
        allowed, retry = limiter.check("a")
        self.assertFalse(allowed)
        self.assertEqual(retry, 60)
        self.assertTrue(limiter.check("b")[0])  # separate key
        now[0] += 59
        self.assertEqual(limiter.check("a"), (False, 1))
        now[0] += 1
        self.assertTrue(limiter.check("a")[0])


if __name__ == "__main__":
    unittest.main()

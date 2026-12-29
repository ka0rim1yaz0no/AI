import concurrent.futures
import socket
import ssl
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import sources


class SourceDeadlines(unittest.TestCase):
    def test_timeout_interrupts_transport_without_mutating_tls_handshake(self):
        deadlines=sources.SOCKET_DEADLINES
        interrupted=threading.Event()
        with socket.socket() as raw, ssl.create_default_context().wrap_socket(
                raw,server_hostname="merchant.example") as secure, \
             patch.object(secure,"shutdown") as tls_shutdown, \
             patch.object(socket.socket,"shutdown",side_effect=lambda *_:interrupted.set()) as stop:
            deadlines.register(secure,time.monotonic()+.05)
            self.assertTrue(interrupted.wait(2))
            stop.assert_called_once_with(secure,socket.SHUT_RDWR)
            tls_shutdown.assert_not_called()

    def test_late_handshake_fails_only_the_public_source_before_writing(self):
        address=(socket.AF_INET,socket.SOCK_STREAM,0,"",("93.184.216.34",443))
        with patch.object(sources,"public_addresses",return_value=[address]), \
             patch.object(sources.socket,"socket"),patch.object(sources.ssl,"create_default_context") as context, \
             patch.object(sources.http.client,"HTTPConnection") as conn:
            sock=context.return_value.wrap_socket.return_value
            interrupted=threading.Event()
            sock.shutdown.side_effect=lambda _:interrupted.set()
            sock.connect.side_effect=lambda _:self.assertTrue(interrupted.wait(2))
            with self.assertRaisesRegex(sources.SourceError,"connection took too long"):
                sources.read_public("https://merchant.example/terms",until=time.monotonic()+.1)
            conn.return_value.request.assert_not_called()
            sock.close.assert_called_once()

    def test_shared_watchdog_cancels_completed_requests_and_interrupts_the_earliest_deadline(self):
        deadlines = sources.SOCKET_DEADLINES
        finished = MagicMock()
        expired = MagicMock()
        interrupted = threading.Event()
        expired.shutdown.side_effect = lambda _: interrupted.set()
        deadlines.register(finished, time.monotonic() + 10)
        worker = deadlines.worker
        try:
            deadlines.register(expired, time.monotonic() + 0.08)
            deadlines.discard(finished)
            self.assertTrue(interrupted.wait(2))
            self.assertIs(deadlines.worker, worker)
            expired.shutdown.assert_called_once_with(socket.SHUT_RDWR)
            finished.shutdown.assert_not_called()
        finally:
            deadlines.discard(finished)
            deadlines.discard(expired)

    def test_partial_https_record_is_rejected_when_a_close_delimited_connection_stalls(self):
        # The response file can own the live socket after HTTPConnection drops its reference.
        interrupted = threading.Event()
        transport = MagicMock()
        transport.shutdown.side_effect = lambda _: interrupted.set()
        addr = (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 443))
        response = MagicMock(status=200)
        response.headers.get_content_type.return_value = "text/html"
        chunks = iter([b"partial"])

        def read(size):
            if chunk := next(chunks, None):
                return chunk
            self.assertTrue(interrupted.wait(2))
            return b""

        response.read1.side_effect = read
        with patch.object(sources, "public_addresses", return_value=[addr]), \
             patch.object(sources.socket, "socket") as raw, \
             patch.object(sources.ssl, "create_default_context") as context, \
             patch.object(sources.http.client, "HTTPConnection") as connection:
            def getresponse():
                connection.return_value.sock = None
                return response

            connection.return_value.getresponse.side_effect = getresponse
            context.return_value.wrap_socket.return_value = transport
            with self.assertRaisesRegex(sources.SourceError, "too long"):
                sources.read_public("https://merchant.example/offer", until=time.monotonic() + 0.15)
        context.return_value.wrap_socket.assert_called_once_with(raw.return_value, server_hostname="merchant.example")
        transport.connect.assert_called_once_with(addr[4])
        transport.shutdown.assert_called_once()
        response.close.assert_called_once()

    def test_capacity_failure_is_attributed_to_the_source_and_releases_dns_slot(self):
        deadlines = sources.SocketDeadlines()
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            with self.assertRaisesRegex(sources.SourceError, "deadline worker"):
                deadlines.register(MagicMock(), time.monotonic() + 1)
        self.assertIsNone(deadlines.worker)
        self.assertFalse(deadlines.deadlines)

        done = concurrent.futures.Future()
        done.set_result(["recovered"])
        with patch.object(sources, "DNS_SLOTS", threading.BoundedSemaphore(1)), \
             patch.object(sources.DNS_WORKERS, "submit", side_effect=[RuntimeError("can't start new thread"), done]):
            with self.assertRaisesRegex(sources.SourceError, "lookup worker"):
                sources.public_addresses("merchant.example", 443, time.monotonic() + 1)
            self.assertEqual(sources.public_addresses("merchant.example", 443, time.monotonic() + 1), ["recovered"])

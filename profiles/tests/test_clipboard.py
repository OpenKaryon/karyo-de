# SPDX-License-Identifier: GPL-3.0-or-later
"""The Wayland client and its framing, against a model of the broker.

test_rust_clipboard.py compares the model with the actual broker.
"""
from pathlib import Path
import socket
import struct
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from clipboard_fixture import PNG, TEXT, Model
from karyo_profiles import clipboard as protocol
from karyo_profiles import clipboard_client as client


class FramingTest(unittest.TestCase):
    def test_binary_png_and_utf8_requests_cross_a_socket_exactly(self):
        a,b=socket.socketpair()
        with a,b:
            for value in (TEXT,PNG):
                protocol.send(a,protocol.request(ord('U'),value=value))
                self.assertEqual(protocol.receive(b),b'\1U'+protocol.ZERO+value)
            a.shutdown(socket.SHUT_WR);self.assertEqual(b.recv(1),b'')

    def test_frame_reader_rejects_truncated_and_overflow_headers(self):
        for content in (bytes([0]),struct.pack('!I',33),struct.pack('!I',protocol.FRAME_LIMIT+1),struct.pack('!I',34)+b'short'):
            a,b=socket.socketpair()
            with a,b:
                a.sendall(content);a.shutdown(socket.SHUT_WR)
                with self.assertRaises(ValueError):protocol.receive(b)

    def test_bad_operations_and_unsupported_or_oversized_content_are_never_sent(self):
        for arguments in ((ord('X'),),('G',),(ord('G'),b'short'),(ord('G'),protocol.ZERO,PNG),(ord('C'),protocol.ZERO,b'\0'),
                          (ord('U'),),(ord('S'),protocol.ZERO,b'image/png'),(ord('U'),protocol.ZERO,b'text/html\0secret'),
                          (ord('U'),protocol.ZERO,b'image/png\0'+bytes(protocol.LIMIT+1))):
            with self.subTest(operation=arguments[0]),self.assertRaises(ValueError):protocol.request(*arguments)
        for size in (33,protocol.FRAME_LIMIT+1):
            with self.subTest(size=size),self.assertRaises(ValueError):protocol.send(None,bytes(size))


class ClientStateTest(unittest.TestCase):
    def setUp(self):self.state=client.Synchronizer();self.broker=Model({1001:'family',1002:'family'});self.writes=[]
    def cycle(self,current,blocked=False,changed=True,clear=False):
        reply=self.broker.exchange(1002,self.state.message(current,blocked,changed,clear))
        return self.state.accept(reply,current,blocked,self.writes.append)

    def test_first_client_seeds_existing_local_clipboard_once(self):
        self.assertEqual(self.cycle(TEXT),TEXT);self.assertFalse(self.writes)
        self.assertEqual(protocol.parse_response(self.broker.exchange(1001,protocol.request(ord('G'))))[2],TEXT)

    def test_new_client_pulls_latest_and_remote_echo_is_not_published(self):
        self.broker.exchange(1001,protocol.request(ord('U'),value=PNG))
        self.assertEqual(self.cycle(TEXT),PNG);self.assertEqual(self.writes,[PNG])
        self.assertEqual(self.state.message(PNG,False,True)[1:2],b'G')
        self.assertEqual(self.cycle(TEXT),TEXT)

    def test_real_copy_during_startup_reply_supersedes_the_seed_instead_of_being_lost(self):
        reply=self.broker.exchange(1002,self.state.message(TEXT,False,True))
        self.assertTrue(self.state.newer_local_copy(TEXT,PNG))
        update=self.state.message(PNG,False,True)
        self.assertEqual(update[1:2],b'U')
        reply=self.broker.exchange(1002,update)
        self.assertEqual(self.state.accept(reply,PNG,False,self.writes.append),PNG)
        self.assertFalse(self.writes)
        other=protocol.parse_response(self.broker.exchange(1001,protocol.request(ord('G'))))
        self.assertEqual(other[2],PNG)

    def test_sensitive_and_unsupported_selections_neither_publish_nor_get_overwritten(self):
        self.broker.exchange(1001,protocol.request(ord('U'),value=PNG))
        self.assertEqual(self.state.message(None,True,True)[1:2],b'G')
        self.assertIsNone(self.cycle(None,blocked=True));self.assertFalse(self.writes)
        self.assertEqual(self.state.known,protocol.ZERO)
        self.assertEqual(self.cycle(TEXT),TEXT)

    def test_failed_local_write_does_not_acknowledge_remote_content(self):
        reply=self.broker.exchange(1001,protocol.request(ord('U'),value=PNG))
        with self.assertRaises(OSError):self.state.accept(reply,TEXT,False,lambda value:(_ for _ in ()).throw(OSError()))
        self.assertEqual(self.state.known,protocol.ZERO)
        self.assertEqual(self.state.accept(reply,TEXT,False,self.writes.append),PNG)

    def test_broker_restart_reseeds_without_erasing_current_clipboard(self):
        self.cycle(TEXT);self.broker.states.clear()
        self.assertEqual(self.cycle(TEXT,changed=False),TEXT)
        self.assertEqual(self.state.message(TEXT,False,False)[1:2],b'S')
        self.assertEqual(self.cycle(TEXT,changed=False),TEXT)

    def test_new_copy_supersedes_a_pending_restart_seed_from_another_client(self):
        self.cycle(TEXT);self.broker.states.clear()
        self.cycle(TEXT,changed=False)
        self.broker.exchange(1001,protocol.request(ord('S'),value=TEXT))
        self.assertEqual(self.cycle(PNG),PNG)
        self.assertFalse(self.writes)
        self.assertEqual(protocol.parse_response(self.broker.exchange(1001,protocol.request(ord('G'))))[2],PNG)

    def test_explicit_clear_and_permission_loss_keep_distinct_semantics(self):
        self.cycle(TEXT)
        self.assertIsNone(self.cycle(TEXT,clear=True));self.assertEqual(self.writes,[b''])
        del self.broker.groups[1002]
        self.assertEqual(self.cycle(TEXT),TEXT);self.assertTrue(self.state.initial)

    def test_corrupt_response_is_rejected_before_touching_local_selection(self):
        for response in (b'\1D'+protocol.ZERO+PNG,b'\1C'+protocol.ZERO,b'\1Z'+protocol.ZERO+TEXT,b'\2N'+protocol.ZERO):
            with self.assertRaises(ValueError):self.state.accept(response,TEXT,False,self.writes.append)
        self.assertFalse(self.writes)

    def test_bounded_reads_stop_large_or_stalled_producers(self):
        code,data=client.bounded_output([sys.executable,'-c','print("ok",end="")'],4)
        self.assertEqual((code,data),(0,b'ok'))
        with self.assertRaises(ValueError):client.bounded_output([sys.executable,'-c','print("too large")'],4)
        started=time.monotonic()
        with self.assertRaises(TimeoutError):client.bounded_output([sys.executable,'-c','import time;time.sleep(5)'],10,timeout=.1)
        self.assertLess(time.monotonic()-started,1)

    def test_sensitive_format_is_never_requested_and_uri_list_stays_local(self):
        for formats in (b'text/plain\nx-kde-passwordManagerHint\n',b'text/uri-list\n'):
            with patch.object(client,'bounded_output',return_value=(0,formats)) as process:
                self.assertEqual(client.clipboard(),(True,None));self.assertEqual(process.call_count,1)

    def test_canonical_png_and_legacy_utf8_offer_keep_exact_bytes(self):
        for formats,target,result in ((b'image/png\ntext/plain\n','image/png',PNG),(b'UTF8_STRING\n','UTF8_STRING',TEXT)):
            content=result.partition(b'\0')[2]
            with patch.object(client,'bounded_output',side_effect=[(0,formats),(0,content)]) as process:
                self.assertEqual(client.clipboard(),(False,result))
                self.assertEqual(process.call_args.args[0][-1],target)


if __name__=='__main__':
    unittest.main()

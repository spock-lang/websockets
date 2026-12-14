import unittest

from websockets.exceptions import ProtocolError
from websockets.frames import CLOSE, CONT, PING, PONG, TEXT, CloseCode, Frame
from websockets.protocol import CLIENT, SERVER, Protocol, State
from websockets.streams import StreamReader


class ControlFrameMaxSizeReproTests(unittest.TestCase):
    """RFC 6455 §5.4 / §5.5: control frames must not be rejected by data max_size."""

    def test_interleaved_ping_during_fragmented_message_at_max_size(self):
        # Default-style message limit: client sends a fragmented message whose total
        # payload equals max_size (8 bytes) with an RFC 6455 §5.4 interleaved 4-byte PING.
        server = Protocol(SERVER, max_size=8)

        # Fragment 1: 6 bytes (within max_size=8), fin=False -> remaining budget is 2 bytes.
        server.receive_data(Frame(TEXT, b"abcdef", fin=False).serialize(mask=True))
        self.assertEqual(server.state, State.OPEN)
        self.assertEqual(len(server.events_received()), 1)
        self.assertEqual(server.data_to_send(), [])

        # Interleaved 4-byte PING control frame (<= 125 bytes per RFC 6455 §5.5).
        # Must succeed and elicit a PONG instead of failing with 1009 PayloadTooBig.
        server.receive_data(Frame(PING, b"ping", fin=True).serialize(mask=True))
        self.assertIsNone(server.parser_exc)
        self.assertEqual(server.state, State.OPEN)
        events = server.events_received()
        self.assertEqual(events, [Frame(PING, b"ping", fin=True)])
        writes = server.data_to_send()
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0], Frame(PONG, b"ping", fin=True).serialize(mask=False))

        # Fragment 2: final 2 bytes -> total 8 bytes == max_size.
        server.receive_data(Frame(CONT, b"gh", fin=True).serialize(mask=True))
        self.assertIsNone(server.parser_exc)
        self.assertEqual(server.state, State.OPEN)
        self.assertEqual(server.events_received(), [Frame(CONT, b"gh", fin=True)])

    def test_control_frame_with_small_fragment_max_size(self):
        # max_size=(1024, 4) limits data fragments to 4 bytes, not RFC 6455 control frames.
        client = Protocol(CLIENT, max_size=(1024, 4))
        ping = Frame(PING, b"12345678", fin=True)
        client.receive_data(ping.serialize(mask=False))
        self.assertIsNone(client.parser_exc)
        self.assertEqual(client.state, State.OPEN)
        self.assertEqual(client.events_received(), [ping])

        close = Frame(CLOSE, b"\x03\xe8going away", fin=True)
        client.receive_data(close.serialize(mask=False))
        self.assertIsNone(client.parser_exc)
        self.assertEqual(client.close_rcvd.code, CloseCode.NORMAL_CLOSURE)
        self.assertEqual(client.close_rcvd.reason, "going away")

    def test_oversized_control_frame_raises_protocol_error_not_payload_too_big(self):
        # RFC 6455 §5.5: control frames > 125 bytes are a ProtocolError (1002),
        # even when max_size is smaller than 126.
        reader = StreamReader()
        # Unmasked PING with 126-byte payload (extended 16-bit length = 126).
        reader.feed_data(b"\x89\x7e\x00\x7e" + b"a" * 126)
        reader.feed_eof()
        parser = Frame.parse(reader.read_exact, mask=False, max_size=64)
        with self.assertRaises(ProtocolError):
            next(parser)

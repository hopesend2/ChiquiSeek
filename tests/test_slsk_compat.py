"""Los parches de aioslsk dependen de su código interno: si una versión nueva lo cambia, se revisan."""
import hashlib
import inspect

from aioslsk.network.network import Network
from aioslsk.shares import utils

from tgshare.client.slsk import _compat


def _sha(fn) -> str:
    return hashlib.sha256(inspect.getsource(fn).encode()).hexdigest()


def test_convert_item_to_file_data_matches_upstream():
    assert _sha(_compat._original_convert) == _compat.UPSTREAM_CONVERT_ITEM_SHA256, (
        "aioslsk cambió convert_item_to_file_data: revisa el parche en slsk/_compat.py")


def test_on_message_received_matches_upstream():
    assert _sha(Network.on_message_received) == _compat.UPSTREAM_ON_MESSAGE_RECEIVED_SHA256, (
        "aioslsk cambió Network.on_message_received: revisa el parche en slsk/_compat.py "
        "(TgNetwork en slsk/net.py)")


def test_install_is_idempotent():
    _compat.install()
    patched = utils.convert_item_to_file_data
    _compat.install()
    assert utils.convert_item_to_file_data is patched
    assert patched is _compat._convert_item_to_file_data

from __future__ import annotations

import os

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from wechat_card_digest.mirror import SQLITE_HEADER, decrypt_database


def _encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(data) + encryptor.finalize()


def test_decrypt_wechat_page_layout(tmp_path) -> None:
    key = bytes(range(32))
    page_size = 4096
    reserve = 80
    payload_end = page_size - reserve
    first_plain = SQLITE_HEADER + b"A" * (payload_end - 16) + b"\x00" * reserve
    second_plain = bytes(index % 251 for index in range(page_size))
    assert len(first_plain) == len(second_plain) == page_size

    iv1 = bytes(range(16))
    iv2 = bytes(range(16, 32))
    encrypted_first = (
        os.urandom(16)
        + _encrypt(key, iv1, first_plain[16:payload_end])
        + iv1
        + b"\x00" * (reserve - 16)
    )
    encrypted_second = (
        _encrypt(key, iv2, second_plain[:payload_end])
        + iv2
        + b"\x00" * (reserve - 16)
    )
    source = tmp_path / "encrypted.db"
    target = tmp_path / "plain.db"
    source.write_bytes(encrypted_first + encrypted_second)
    pages = decrypt_database(source, target, key)
    assert pages == 2
    expected_first = first_plain[:payload_end] + b"\x00" * reserve
    expected_second = second_plain[:payload_end] + b"\x00" * reserve
    assert target.read_bytes() == expected_first + expected_second

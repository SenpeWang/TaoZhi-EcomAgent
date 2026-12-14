"""已授权内容的个人信息最小化；外部模型始终接收脱敏文本。"""

from __future__ import annotations

import re
from typing import Any

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/-]+=*", re.IGNORECASE)
_API_KEY_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|(?:ghp|github_pat)_[A-Za-z0-9_]{16,})"
)
_DSN_CRED_RE = re.compile(r"(://[^:\s/@]+:)([^@\s/]+)(@)")
_MOBILE_RE = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?(1[3-9]\d)[-\s]?(\d{4})[-\s]?(\d{4})(?!\d)")
_ID_CARD_RE = re.compile(r"(?<!\d)(\d{4})\d{10}(\d{3}[0-9Xx])(?!\w)")
_EMAIL_RE = re.compile(r"([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_ADDRESS_RE = re.compile(r"((?:收货地址|客户地址|详细地址|地址)\s*[：:])\s*[^\n；;。]{3,}")


def redact(value: Any) -> str:
    """对文本中的密钥、凭据、手机号、身份证号、邮箱与收货地址进行脱敏替换。

    Args:
        value: 待脱敏的原始文本或可序列化对象。

    Returns:
        脱敏后的字符串。
    """
    if value is None:
        return ""
    text = str(value)
    text = _DSN_CRED_RE.sub(r"\1***\3", text)
    text = _BEARER_RE.sub(r"\1已隐藏的凭据", text)
    text = _API_KEY_RE.sub("已隐藏的密钥", text)
    text = _MOBILE_RE.sub(r"\1****\3", text)
    text = _ID_CARD_RE.sub(r"\1**********\2", text)
    text = _EMAIL_RE.sub(r"\1***@\3", text)
    text = _ADDRESS_RE.sub(r"\1已隐藏", text)
    return text

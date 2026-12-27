"""대조 기록 공용 — 시각 고정, 네트워크 차단, 실제 시각 가리기.

기록 스크립트가 서비스 코드를 import하기 전에 freeze()를 부른다. datetime.datetime·date를 고정 시각을 돌려주는
하위 클래스로 바꾸므로 그 뒤에 `from datetime import datetime`을 하는 모듈은 모두 고정 시각을 본다.
SQL의 CURRENT_TIMESTAMP는 고정되지 않으므로 결과에 찍힌 실제 시각은 mask_real_timestamps로 가린다."""
import datetime as _dt
import re
import socket
import time

REAL_DATETIME, REAL_DATE = _dt.datetime, _dt.date
KST = _dt.timezone(_dt.timedelta(hours=9))


def freeze(frozen):
    """frozen: 시간대가 있는 datetime. 이 프로세스의 '지금'을 그 시각으로 고정한다."""

    class _MetaDatetime(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, REAL_DATETIME)

    class FrozenDatetime(REAL_DATETIME, metaclass=_MetaDatetime):
        @classmethod
        def now(cls, tz=None):
            value = frozen.astimezone(tz) if tz is not None else frozen.astimezone()
            return cls(value.year, value.month, value.day, value.hour, value.minute, value.second,
                       tzinfo=value.tzinfo if tz is not None else None)

        @classmethod
        def utcnow(cls):
            value = frozen.astimezone(_dt.timezone.utc)
            return cls(value.year, value.month, value.day, value.hour, value.minute, value.second)

        @classmethod
        def today(cls):
            return cls.now()

    class _MetaDate(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, REAL_DATE)

    class FrozenDate(REAL_DATE, metaclass=_MetaDate):
        @classmethod
        def today(cls):
            local = frozen.astimezone()
            return cls(local.year, local.month, local.day)

    _dt.datetime, _dt.date = FrozenDatetime, FrozenDate
    stamp = frozen.timestamp()
    time.time = lambda: stamp
    time.sleep = lambda *_args, **_kwargs: None


def block_network():
    """가짜로 바꾸지 않은 외부 호출이 실제로 나가지 않게 막는다(바로 실패한다)."""
    def blocked(*_args, **_kwargs):
        raise OSError("network blocked for golden run")

    socket.socket.connect = blocked
    socket.create_connection = blocked
    socket.getaddrinfo = blocked


def day(frozen, offset=0):
    """고정 시각의 한국 날짜에서 offset일 뒤(YYYY-MM-DD)."""
    base = frozen.astimezone(KST)
    return (REAL_DATE(base.year, base.month, base.day) + _dt.timedelta(days=offset)).isoformat()


_STAMP = re.compile(r"20\d\d-\d\d-\d\d \d\d:\d\d:\d\d")


def mask_real_timestamps(text, frozen):
    """실제 오늘(±1일) 날짜로 찍힌 'YYYY-MM-DD HH:MM:SS'를 가린다. 고정 날짜와 같은 날이면 그대로 둔다."""
    real_days = {(REAL_DATETIME.now(_dt.timezone.utc) + _dt.timedelta(days=d)).strftime("%Y-%m-%d") for d in (-1, 0, 1)}
    real_days.discard(day(frozen))
    return _STAMP.sub(lambda m: "REAL-TS" if m.group(0)[:10] in real_days else m.group(0), text)

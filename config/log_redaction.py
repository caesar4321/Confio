"""No JWT is ever written to a log, whichever line logs it.

Our access and refresh tokens and Firebase ID tokens are all JWTs. Installed
from users/apps.py as the record factory, so it covers every logger and handler.
"""
import logging
import re

# A whole dotted run, tried only from its first character: the time stays
# linear however long or repetitive a client-supplied value is.
_DOTTED = re.compile(r'(?<![\w-])[\w-]+(?:\.[\w-]*)+')


def _redact(text):
    def replace(match):
        run = match.group()
        start = run.find('eyJ')  # every JWT header starts with '{"' in base64url
        return run if start < 0 or len(run) - start < 20 else run[:start] + '[jwt]'
    return _DOTTED.sub(replace, text)


def install():
    make_record = logging.getLogRecordFactory()
    if getattr(make_record, 'redacts_jwts', False):
        return

    def factory(*args, **kwargs):
        record = make_record(*args, **kwargs)
        try:
            message = record.getMessage()
        except Exception:  # a badly formatted call: logging reports it itself
            return record
        if 'eyJ' in message:
            redacted = _redact(message)
            if redacted != message:
                record.msg, record.args = redacted, None
        if isinstance(record.exc_info, tuple) and record.exc_info[0]:
            trace = logging.Formatter().formatException(record.exc_info)
            if 'eyJ' in trace:  # formatters print exc_text when it is already set
                record.exc_text = _redact(trace)
        return record

    factory.redacts_jwts = True
    logging.setLogRecordFactory(factory)

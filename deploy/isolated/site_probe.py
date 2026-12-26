"""Appended to probe.py only for the existing promoted before/after and verify reads."""
import fcntl
import hashlib
import os
import re
import sys
import time

if __name__ == "__main__":
    api = sys.modules[__name__]
else:
    from . import probe as api


def projection(audit_sql):
    # Same connection, one read-only statement and one MVCC snapshot. Keep
    # revisions, not a notification URL, credential, directory DSL or token.
    return """SELECT json_build_object('directory',sample,'approval',(""" + audit_sql.rstrip(";") + """),
        'sources',coalesce((SELECT json_agg(json_build_array(id,last_successful_run_id,enabled,
                      schedule_enabled,deleted,xmin::text) ORDER BY id) FROM directory_sources),'[]'::json),
        'notifications',coalesce((SELECT json_agg(json_build_array(id,enabled,channel,auth_type,
                      url<>'',credential_id IS NOT NULL,xmin::text) ORDER BY id)
                      FROM quota_reset_notification_settings),'[]'::json)) FROM ae_directory_read;"""


def sample(cursor, key=None, point=None):
    """One bounded slice per boundary. Verification hashes the original prefix without appending."""
    api.check(cursor >= 0)
    path = api.RECEIPTS / "site-traffic"
    started = time.time_ns()
    data = api.audit()
    if key is None:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            left = cursor
            while left:
                piece = stream.read(min(left, 65536))
                api.check(piece)
                digest.update(piece)
                left -= len(piece)
        return dict(data=data, sha="sha256:" + digest.hexdigest())
    api.check(re.fullmatch("[a-f0-9]{64}", key) and point in ("before", "after"))
    with path.open("r+b", buffering=0) as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        size = stream.seek(0, os.SEEK_END) - cursor
        api.check(0 <= size <= 4 * 1024 * 1024)
        stream.seek(cursor)
        prior = stream.read(size)
        api.check(len(prior) == size)
        marker = api.encode(dict(event="boundary", key=key, point=point, started_ns=started,
                                 data=data, at_ns=time.time_ns())) + b"\n"
        api.check(stream.write(marker) == len(marker))
        os.fsync(stream.fileno())
        return dict(offset=cursor, raw=(prior + marker).decode())


if __name__ == "__main__":
    api.enclosed()
    api.check(api.PREPARED and os.environ["AE_ISOLATED_SLOT"] == "promoted")
    api.DB_AUDIT = projection(api.DB_AUDIT)
    operation, offset, *scope = sys.argv[1:]
    api.check((operation, len(scope)) in (("site-window", 2), ("site-verify", 0)))
    print(api.encode(sample(int(offset), *scope)).decode())

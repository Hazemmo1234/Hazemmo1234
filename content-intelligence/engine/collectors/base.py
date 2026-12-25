"""Run bookkeeping shared by all collectors: isolation, resume, health."""
import logging
import traceback

from .. import safety
from ..http import Blocked, RateLimited, SourceError
from ..timeutil import age_days, utcnow

log = logging.getLogger("ci")


class Skip(Exception):
    """Collector cannot run and this is expected (for example, no API key)."""


class Run:
    """Context for one collector run. Errors are recorded and never escape to other collectors."""

    def __init__(self, con, source_id, force=False, max_failures=4):
        self.con, self.source, self.force, self.max_failures = con, source_id, force, max_failures
        self.ok = self.failed = self.skipped = self.records = self.new = 0
        self.consecutive, self.errors, self.stop = 0, [], False

    def __enter__(self):
        self.id = self.con.execute("INSERT INTO collector_runs(source_id,started_at) VALUES(?,?)", (self.source, utcnow())).lastrowid
        self.con.commit()
        return self

    def fresh(self, unit, hours):
        if self.force:
            return False
        r = self.con.execute("SELECT last_success FROM collector_state WHERE source_id=? AND unit=?", (self.source, unit)).fetchone()
        return bool(r) and age_days(r[0]) * 24 < hours

    def units(self, items, hours, key=str):
        """Yield units that are due. Stops once the source keeps refusing."""
        for it in items:
            if self.stop:
                return
            if self.fresh(key(it), hours):
                self.skipped += 1
            else:
                yield it

    def attempt(self, unit, fn):
        """Do one unit of work atomically. Returns fn's result, or None on failure."""
        try:
            res = fn()
            self.con.execute("INSERT INTO collector_state VALUES(?,?,?) ON CONFLICT DO UPDATE SET last_success=excluded.last_success",
                             (self.source, unit, utcnow()))
            self.con.commit()
            self.ok += 1
            self.consecutive = 0
            return res
        except Exception as e:  # noqa: BLE001 - a bad unit must not end the run
            self.con.rollback()
            self.failed += 1
            self.consecutive += 1
            self.errors.append(safety.scrub(f"{unit}: {e if isinstance(e, SourceError) else type(e).__name__ + ': ' + str(e)[:200]}"))
            log.warning("%s | %s", self.source, self.errors[-1])
            if not isinstance(e, SourceError):
                log.debug(traceback.format_exc())
            if isinstance(e, (Blocked, RateLimited)) or self.consecutive >= self.max_failures:
                self.stop = True
            return None

    def count(self, is_new):
        self.records += 1
        self.new += bool(is_new)

    def __exit__(self, et, ev, tb):
        if et and issubclass(et, Skip):
            status, err = "skipped", str(ev)
        elif et and issubclass(et, Exception):
            self.con.rollback()
            status, err = "failed", safety.scrub(f"{et.__name__}: {ev}")
        else:
            status = "failed" if self.failed and not self.ok else "partial" if self.failed else "ok" if self.ok else "fresh" if self.skipped else "ok"
            err = "; ".join(dict.fromkeys(self.errors[:4])) or None
        self.con.execute("UPDATE collector_runs SET finished_at=?,status=?,units_ok=?,units_failed=?,units_skipped=?,records=?,new_records=?,error=? WHERE id=?",
                         (utcnow(), status, self.ok, self.failed, self.skipped, self.records, self.new, err, self.id))
        self.con.commit()
        self.status = status
        log.info("%s: %s | ok %d, failed %d, still fresh %d | records %d (%d new)%s", self.source, status, self.ok, self.failed,
                 self.skipped, self.records, self.new, f" | {err[:200]}" if err else "")
        return bool(et) and issubclass(et, Exception) and not issubclass(et, KeyboardInterrupt)

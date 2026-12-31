import json
import sqlite3
from decimal import Decimal as D

import pytest

from mavoryx.__main__ import main
from mavoryx.market.models import PUBLIC, SYNTHETIC, Funding
from mavoryx.report import report
from mavoryx.scenario import START, quote, scan
from mavoryx.storage import Fault, Ledger, LedgerError
from mavoryx.strategy import Strategy


def test_each_transition_recovers_on_restart(tmp_path):
    db = tmp_path / "cycle.sqlite3"
    due = START + 90000
    observations = [
        (1000, scan(due=due)),
        (3000, quote(START + 3000, "60.60", size="1", due=due)),
        (5000, Fault("quote", "TimeoutError")),
        (91000, quote(START + 91000, "59.5", size=".01")),
        (93000, quote(START + 93000, "59.5", size=".4")),
        (95000, quote(START + 95000, "59.5")),
        (97000, (Funding("SOLUSDT", due, D(".0002"), D("60")),)),
    ]
    for offset, event in observations:
        with Ledger(db, SYNTHETIC) as ledger:
            ledger.add(START + offset, event)
            before = report(ledger)
        with Ledger(db, SYNTHETIC) as ledger:
            assert ledger.add(START + offset, event) == []
            assert report(ledger) == before
    with Ledger(db, SYNTHETIC, readonly=True) as ledger:
        r = report(ledger)
        assert r["events"] == 7 and r["trades"] == 1 and r["fills"] == 3
        assert r["recent_trades"][0]["reason"] == "monitor_failure"
        assert r["funding_usdt"] == D("-.003") and r["position"] is None


def test_database_failure_rolls_back_entry_and_protection(tmp_path):
    db = tmp_path / "atomic.sqlite3"
    with Ledger(db, SYNTHETIC) as ledger:
        ledger.add(START + 1000, scan())
        before = ledger.state
        ledger.db.execute("""CREATE TEMP TRIGGER simulate_io_failure BEFORE UPDATE ON metadata
                           BEGIN SELECT RAISE(ABORT,'test write failure'); END""")
        with pytest.raises(sqlite3.Error):
            ledger.add(START + 3000, quote(START + 3000, "60.60"))
        assert ledger.state == before and ledger.count == 1
    with Ledger(db, SYNTHETIC) as ledger:
        assert ledger.state == before and not ledger.state.position
        ledger.add(START + 50000, quote(START + 50000, "60.60"))
        assert not ledger.state.active and report(ledger)["fills"] == 0


def test_concurrent_stale_writer_and_wrong_context(tmp_path):
    db = tmp_path / "shared.sqlite3"
    with Ledger(db, SYNTHETIC) as first, Ledger(db, SYNTHETIC) as second:
        first.add(START + 1000, scan())
        with pytest.raises(LedgerError, match="writer"):
            second.add(START + 1200, Fault("feed", "timeout"))
    with pytest.raises(LedgerError):
        Ledger(db, PUBLIC)
    with pytest.raises(LedgerError):
        Ledger(db, SYNTHETIC, Strategy(fast=8))
    with Ledger(tmp_path / "public.sqlite3", PUBLIC) as public:
        with pytest.raises(ValueError):
            public.add(START + 1000, scan())
        assert public.count == 0


@pytest.mark.parametrize(
    "corrupt",
    [
        "DELETE FROM journal WHERE seq=2",
        "UPDATE journal SET result='{}' WHERE seq=1",
        "UPDATE journal SET event_key='scan/0' WHERE seq=1",
    ],
)
def test_ledger_tampering_rejected(tmp_path, corrupt):
    db = tmp_path / "tamper.sqlite3"
    with Ledger(db, SYNTHETIC) as ledger:
        ledger.add(START + 1000, scan())
        ledger.add(START + 3000, quote(START + 3000, "60.60"))
        with ledger.db:
            ledger.db.execute(corrupt)
    with pytest.raises(LedgerError):
        Ledger(db, SYNTHETIC, readonly=True)


def test_cli_offline_without_cwd_and_readonly(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("socket.getaddrinfo", lambda *args: pytest.fail("network"))
    db = tmp_path / "paper-data/replay.sqlite3"
    assert main(["status"]) == 2 and not db.exists()
    capsys.readouterr()
    assert main(["replay"]) == 0
    summary = json.loads(capsys.readouterr().out)
    before = db.read_bytes()
    assert main(["status", "--history"]) == 0
    after = json.loads(capsys.readouterr().out)
    assert len(after.pop("history")) == 9
    assert summary == after and db.read_bytes() == before
    assert main(["paper", "--seconds", "1", "--db", str(db)]) == 2
    assert db.read_bytes() == before
    assert main(["replay"]) == 0
    assert db.read_bytes() == before


def test_brief_shows_real_ledger_results(tmp_path, capsys):
    db = tmp_path / "brief.db"
    assert main(["replay", "--brief", "--db", str(db)]) == 0
    text = capsys.readouterr().out
    assert "离线合成行情" in text and "79.91362710" in text
    assert "当前空仓" in text and "below_notional" in text and "stop_loss" in text
    assert main(["status", "--brief", "--db", str(db)]) == 0
    assert capsys.readouterr().out == text

"""What was saved is on the disk before the next step, also if the power fails."""

import pytest

from drivenorm.normalize.ledger import Ledger
from drivenorm.store import Store

FULL = 2


@pytest.mark.waits_for_the_disk
@pytest.mark.parametrize("kind", [Store, Ledger])
def test_the_databases_wait_for_the_disk(tmp_path, kind):
    made = kind(tmp_path / "x.db", "me")
    try:
        with made.db:  # as for every change
            assert made.db.execute("PRAGMA synchronous").fetchone()[0] == FULL
    finally:
        made.close()

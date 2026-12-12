import errno
from pathlib import Path

import pytest
from makersfridge_web import custom_catalogs


@pytest.mark.parametrize("winerror", [5, 32, 33, None])
def test_cache_replacement_retries_only_windows_sharing_and_access_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, winerror: int | None,
) -> None:
    old = tmp_path / "cache.sqlite"
    old.write_bytes(b"old")
    new = tmp_path / "new.sqlite"
    new.write_bytes(b"new")
    replace = Path.replace
    waits: list[float] = []
    calls = 0

    def replace_once_unavailable(source: Path, target: Path) -> Path:
        nonlocal calls
        calls += 1
        if calls == 1:
            error = PermissionError(errno.EACCES, "replacement blocked")
            if winerror is not None:
                error.winerror = winerror
            raise error
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", replace_once_unavailable)
    monkeypatch.setattr(custom_catalogs, "sleep", waits.append)
    if winerror is None:
        with pytest.raises(PermissionError):
            custom_catalogs._replace_cache(new, old)
        assert waits == []
        assert old.read_bytes() == b"old"
    else:
        custom_catalogs._replace_cache(new, old)
        assert len(waits) == 1
        assert old.read_bytes() == b"new"

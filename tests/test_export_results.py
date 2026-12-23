import tarfile
from pathlib import Path

from scripts import export_results


def test_only_published_records_are_sent(tmp_path, monkeypatch):
    monkeypatch.delenv("SUDO_USER", raising=False)
    folder = tmp_path / "cenario-AD-mixture-r0" / "pronto"
    folder.mkdir(parents=True)
    for name in ("manifest.json", "steps.csv", "0.alerts.jsonl"):
        (folder / name).write_text(name)
    calls = []

    def inspect(cmd, check):
        calls.append(cmd)
        assert check and cmd[0] == "rsync" and cmd[-1] == "central:/resultados/"
        with tarfile.open(Path(cmd[-2])) as archive:
            assert archive.getnames() == [f"{folder.parent.name}/pronto/{name}"
                                          for name in ("manifest.json", "steps.csv")]
    monkeypatch.setattr(export_results.subprocess, "run", inspect)
    export_results.export_results([folder], "central:/resultados")
    assert len(calls) == 1

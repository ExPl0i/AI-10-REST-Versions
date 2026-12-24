"""З3. Конвейер не пропускает изменение, которое ломает клиентов."""

import pathlib
import shutil
import subprocess

import pytest
import yaml
from conftest import SERVER, filled, secret

KEY = {"0305b95dc5", "3c0b42006c", "3ec3384b2e", "4178e40f50", "50532a874c",
       "91bf40e7c0", "98ab380a0c", "9aae631f3a", "9c40af363b", "dfe47ec400"}


def test_review():
    """Таблица в ответы.md: десять изменений контракта, буквы С и Н."""
    rows = {row[0]: row[2].upper() for row in filled("№", 3)}
    assert len(rows) == 10, f"заполнено строк: {len(rows)} из 10"
    wrong = [number for number, letter in rows.items() if secret(f"b35:{number}:{letter}") not in KEY]
    assert not wrong, f"посмотрите еще раз на строки {', '.join(wrong)}"


def test_breaking():
    import compat
    found = [{"level": 1, "text": "а", "operation": "GET", "path": "/x"}, {"level": 2, "text": "б"},
             {"level": 3, "text": "поле удалено", "operation": "GET", "path": "/trips"}]
    assert compat.breaking(found) == ["ERR GET /trips: поле удалено"], "мешают слиянию только изменения уровня ERR"
    assert compat.breaking([]) == []


@pytest.fixture
def repository(tmp_path):
    """Репозиторий с одним коммитом: в нем нынешний контракт."""
    def git(*command):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *command], cwd=tmp_path, check=True,
                       capture_output=True)

    for name in ("openapi/v2.yaml", "tools/compat.py"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        shutil.copy(SERVER / name, tmp_path / name)
    git("init", "-b", "main")
    git("add", "-A")
    git("commit", "-m", "контракт")
    return tmp_path


def test_old_contract(repository):
    import compat
    contract = repository / "openapi/v2.yaml"
    was = contract.read_text(encoding="utf-8")
    contract.write_text("другой", encoding="utf-8")
    assert compat.old_contract("main", repository).strip() == was.strip()
    assert contract.read_text(encoding="utf-8") == "другой", "рабочая папка не меняется"


def edit(contract: dict, name: str) -> None:
    schemas = contract["components"]["schemas"]
    if name == "поле в ответе":
        schemas["Trip"]["properties"]["driver"] = {"type": "string"}
    elif name == "необязательное поле в запросе":
        schemas["NewTrip"]["properties"]["driver"] = {"type": "string"}
    elif name == "обязательное поле в запросе":
        schemas["NewTrip"]["properties"]["driver"] = {"type": "string"}
        schemas["NewTrip"].setdefault("required", []).append("driver")
    elif name == "переименование":
        trip = schemas["Trip"]
        trip["properties"]["distance"] = trip["properties"].pop("distance_km")
        trip["required"] = ["distance" if one == "distance_km" else one for one in trip["required"]]


@pytest.mark.parametrize("name, code", [
    ("без изменений", 0), ("поле в ответе", 0), ("необязательное поле в запросе", 0),
    ("обязательное поле в запросе", 1), ("переименование", 1)])
def test_two_versions(repository, name, code):
    """То же, что делает конвейер: контракт из папки против контракта из ветки main."""
    path = repository / "openapi/v2.yaml"
    contract = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(contract, name)
    path.write_text(yaml.safe_dump(contract, allow_unicode=True, sort_keys=False), encoding="utf-8")
    import sys
    done = subprocess.run([sys.executable, "-X", "utf8", "tools/compat.py", "main"], cwd=repository,
                          capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == code and ("ERR" in done.stdout) is bool(code), done.stdout + done.stderr


@pytest.fixture(scope="module")
def jobs() -> dict:
    text = pathlib.Path(SERVER / ".forgejo/workflows/ci.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["jobs"]


def test_job(jobs):
    steps = jobs["contract"]["steps"]
    checkout = next(step for step in steps if "checkout" in step.get("uses", ""))
    assert checkout["with"]["fetch-depth"] == 0, "без истории контракта ветки main не будет"
    check = next(step for step in steps if "compat.py" in step.get("run", ""))
    assert "github.base_ref" in check["run"], "сравниваем с веткой, в которую сливаем"
    assert "pull_request" in check["if"], "после слияния сравнивать уже не с чем"
    assert "if" not in jobs["contract"], "условие – у шага: пропущенное задание остановит и сборку образов"


def test_images_wait_for_the_contract(jobs):
    assert "contract" in jobs["images"]["needs"]

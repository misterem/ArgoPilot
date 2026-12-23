"""Database tests: db.py and the data access functions, called directly on a `session` (no HTTP)."""

import pytest
import sqlalchemy.exc
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

import catalogue
import db
import farms
import plots
from models import Emitter, FarmIn, FarmPatch, PlotIn, PlotPatch, Soil
from problems import ProblemError
from schema import load

ROWS = {
    "farms": {"id": "farm-1", "name": "Farm"},
    "crops": {"id": "crop-1", "name": "Crop"},
    "soils": {"id": "soil-1", "name": "Soil", "available_water_mm_per_m": 175},
    "emitters": {"id": "emitter-1", "name": "Emitter", "flow_lph": 1.6},
    "plots": {
        "id": "plot-1",
        "farm_id": "farm-1",
        "name": "Plot",
        "area_m2": 1000.5,
        "crop_id": "crop-1",
        "planting_date": "2026-03-01",
        "soil_id": "soil-1",
        "row_spacing_m": 1.5,
        "emitter_spacing_m": 0.4,
        "emitter_id": "emitter-1",
        "lat": 31.25,
        "lon": -34.79,
    },
    "plot_photos": {"plot_id": "plot-1", "key": "farm-1/plot-1/photo", "content_type": "image/png"},
}
MIXED_CASE = ["banana", "Zebra", "apple", "Éclair", "Apple"]
CODEPOINT_ORDER = ["Apple", "Zebra", "apple", "banana", "Éclair"]


def insert(conn, table: str, row: dict) -> None:
    columns = ", ".join(row)
    conn.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({', '.join(':' + c for c in row)})"), row)


@pytest.fixture
def rows(session):
    """One valid, committed row in every table."""
    for table, row in ROWS.items():
        insert(session, table, row)
    session.commit()
    return session


@pytest.fixture
def crops_loaded(session):
    load(session.connection(), "catalogue.sql")
    session.commit()
    return session


def new_farm(session, name: str = "Farm") -> str:
    return farms.create_farm(FarmIn(name=name), session)["id"]


def new_plot(session, plot_body: dict, **changes) -> dict:
    return plots.create_plot(PlotIn(**{**plot_body, **changes}), session)


def problem_status(call, *args) -> int:
    with pytest.raises(ProblemError) as caught:
        call(*args)
    return caught.value.status


# --- db.py: URLs, engines, connections, exists ---


def test_sqlite_url_is_an_absolute_read_write_file():
    for given, filename in [("sqlite:///some.db", "some.db"), ("sqlite://", "registry.db")]:
        url = db.engine_url(given)
        assert url.database == (db.SERVICE_DIR / filename).resolve().as_uri()
        assert url.query == {"mode": "rw", "uri": "true"}


@pytest.mark.parametrize("scheme", ["postgresql", "postgres", "postgresql+psycopg"])
def test_postgres_url_uses_psycopg(scheme):
    assert db.engine_url(f"{scheme}://u:p@h:5432/d").drivername == "postgresql+psycopg"


def test_postgres_engine_is_pooled_and_cached():
    url = "postgresql://u:p@127.0.0.1:1/never-connected"
    engine = db.get_engine(url)
    assert engine.dialect.driver == "psycopg"
    assert engine.pool.timeout() == 5
    assert db.get_engine(url) is engine


@pytest.fixture
def database_file(tmp_path, monkeypatch):
    path = tmp_path / "registry.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        load(conn, "schema.sql")
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")


def test_get_db_keeps_committed_and_rolls_back_uncommitted_writes(database_file):
    connections = db.get_db()
    conn = next(connections)
    insert(conn, "farms", {"id": "kept", "name": "Kept"})
    conn.commit()
    insert(conn, "farms", {"id": "lost", "name": "Lost"})
    connections.close()
    assert conn.closed

    connections = db.get_db()
    conn = next(connections)
    assert db.exists(conn, "farms", "kept")
    assert not db.exists(conn, "farms", "lost")
    connections.close()


def test_get_db_enforces_foreign_keys(database_file):
    connections = db.get_db()
    with pytest.raises(IntegrityError):
        insert(next(connections), "plots", ROWS["plots"])
    connections.close()


def test_get_db_on_a_missing_file_is_503_and_creates_nothing(tmp_path, monkeypatch):
    path = tmp_path / "absent.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    assert problem_status(next, db.get_db()) == 503
    assert not path.exists()


def test_get_db_with_an_exhausted_pool_is_503(monkeypatch):
    class ExhaustedEngine:
        def connect(self):
            raise sqlalchemy.exc.TimeoutError("QueuePool limit reached")

    monkeypatch.setattr(db, "get_engine", lambda url: ExhaustedEngine())
    assert problem_status(next, db.get_db()) == 503


@pytest.mark.parametrize("table", ["farms", "crops", "soils", "emitters", "plots"])
def test_exists(rows, table):
    row_id = ROWS[table]["id"]
    assert db.exists(rows, table, row_id)
    assert not db.exists(rows, table, row_id.upper())
    assert not db.exists(rows, table, "")


# --- Round trips. session.rollback() before a read proves that the write was committed. ---


@pytest.mark.parametrize("name", ["Farm", "Ферма №1 🌱", "O'Brien; DROP TABLE farms", "  padded  "])
def test_farm_round_trip(session, name):
    farm = farms.create_farm(FarmIn(name=name), session)
    session.rollback()
    assert farms.get_farm(farm["id"], session) == farm == {"id": farm["id"], "name": name}


def test_farm_update_and_delete(session):
    farm_id, other = new_farm(session, "Old"), new_farm(session, "Other")
    updated = farms.update_farm(farm_id, FarmPatch(name="New"), session)
    session.rollback()
    assert farms.get_farm(farm_id, session) == updated == {"id": farm_id, "name": "New"}

    farms.delete_farm(farm_id, session)
    session.rollback()
    assert problem_status(farms.get_farm, farm_id, session) == 404
    assert farms.list_farms(session) == [{"id": other, "name": "Other"}]


def test_plot_round_trip(crops_loaded, plot_body):
    body = {**plot_body, "farm_id": new_farm(crops_loaded), "area_m2": 0.1 + 0.2, "lat": -90, "lon": 179.123456789}
    plot = plots.create_plot(PlotIn(**body), crops_loaded)
    crops_loaded.rollback()
    assert plots.get_plot(plot["id"], crops_loaded) == plot == {"id": plot["id"], **body}


def test_plot_update_and_delete(crops_loaded, plot_body):
    farm_id = new_farm(crops_loaded)
    plot = new_plot(crops_loaded, plot_body, farm_id=farm_id)
    other = new_plot(crops_loaded, plot_body, farm_id=farm_id, name="Other")
    changes = {"name": "Renamed", "planting_date": "2026-04-05", "soil_id": "sand"}
    updated = plots.update_plot(plot["id"], PlotPatch(**changes), crops_loaded)
    crops_loaded.rollback()
    assert plots.get_plot(plot["id"], crops_loaded) == updated == {**plot, **changes}

    plots.delete_plot(plot["id"], crops_loaded)
    crops_loaded.rollback()
    assert plots.list_plots(crops_loaded) == [other]


@pytest.mark.parametrize(("table", "model"), [("soils", Soil), ("emitters", Emitter)])
def test_catalogue_round_trip(rows, table, model):
    assert catalogue._list_route(table, model)(rows) == [ROWS[table]]
    assert catalogue._get_route(table, model, "Item")(ROWS[table]["id"], rows) == ROWS[table]


# --- Constraints ---


@pytest.mark.parametrize(("table", "column"), [(table, column) for table, row in ROWS.items() for column in row])
def test_missing_required_field(rows, table, column):
    row = {**ROWS[table]}
    # Everything else must be valid, so make the row's unique values new ones.
    if table == "plot_photos":
        rows.execute(text("DELETE FROM plot_photos"))
    else:
        row |= {"id": "new-id", "name": "New name"}
    del row[column]
    with pytest.raises(IntegrityError, match=column):
        insert(rows, table, row)


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("plots", "farm_id"),
        ("plots", "crop_id"),
        ("plots", "soil_id"),
        ("plots", "emitter_id"),
        ("plot_photos", "plot_id"),
    ],
)
def test_unknown_reference(rows, table, column):
    row = {**ROWS[table], column: "unknown"}
    if table == "plots":
        row |= {"id": "new-id", "name": "New name"}
    with pytest.raises(IntegrityError, match="(?i)foreign key"):
        insert(rows, table, row)


@pytest.mark.parametrize("table", ROWS)
def test_duplicate_primary_key(rows, table):
    row = {**ROWS[table]}
    if table == "plots":
        row["name"] = "New name"
    with pytest.raises(IntegrityError, match="(?i)unique"):
        insert(rows, table, row)


def test_duplicate_plot_name_on_one_farm(rows):
    with pytest.raises(IntegrityError, match="(?i)unique"):
        insert(rows, "plots", {**ROWS["plots"], "id": "new-id"})


def test_farm_with_plots_cannot_be_deleted(rows):
    assert problem_status(farms.delete_farm, "farm-1", rows) == 409
    with pytest.raises(IntegrityError, match="(?i)foreign key"):
        rows.execute(text("DELETE FROM farms WHERE id = 'farm-1'"))


def test_deleting_a_plot_deletes_its_photo_row(rows):
    plots.delete_plot("plot-1", rows)
    assert rows.execute(text("SELECT COUNT(*) FROM plot_photos")).scalar() == 0


def test_functions_report_constraint_errors_and_write_nothing(crops_loaded, plot_body):
    farm_id = new_farm(crops_loaded)
    first = new_plot(crops_loaded, plot_body, farm_id=farm_id, name="First")
    second = new_plot(crops_loaded, plot_body, farm_id=farm_id, name="Second")

    assert problem_status(lambda: new_plot(crops_loaded, plot_body, name="Third")) == 422  # plot_body's farm is unknown
    assert problem_status(lambda: new_plot(crops_loaded, plot_body, farm_id=farm_id, name="First")) == 409
    crops_loaded.rollback()
    assert problem_status(plots.update_plot, second["id"], PlotPatch(name="First"), crops_loaded) == 409
    crops_loaded.rollback()
    assert plots.list_plots(crops_loaded) == [first, second]


# --- Lists and filters with mixed-case names ---


def test_lists_are_empty_on_an_empty_database(session):
    assert farms.list_farms(session) == []
    assert plots.list_plots(session) == []


def test_farms_with_mixed_case_names_are_in_codepoint_order(session):
    for name in MIXED_CASE:
        new_farm(session, name)
    assert [farm["name"] for farm in farms.list_farms(session)] == CODEPOINT_ORDER


def test_plots_with_mixed_case_names_filtered_by_farm(crops_loaded, plot_body):
    # "Apple" and "apple" on one farm are two plots: names are unique case-sensitively.
    farm_id, other = sorted([new_farm(crops_loaded, "farm"), new_farm(crops_loaded, "FARM")])
    for name in MIXED_CASE:
        new_plot(crops_loaded, plot_body, farm_id=farm_id, name=name)
    for name in ["apple", "Banana"]:
        new_plot(crops_loaded, plot_body, farm_id=other, name=name)

    def listed(filter_id=None):
        return [(plot["farm_id"], plot["name"]) for plot in plots.list_plots(crops_loaded, filter_id)]

    first_farm = [(farm_id, name) for name in CODEPOINT_ORDER]
    second_farm = [(other, "Banana"), (other, "apple")]
    assert listed(farm_id) == first_farm
    assert listed(other) == second_farm
    assert listed() == first_farm + second_farm
    assert listed("unknown") == []

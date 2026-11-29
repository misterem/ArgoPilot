"""POST and GET /v1/plots/{id}/photo against a moto fake S3: no AWS account, no network.

photos._s3() builds its boto3 client on every request and reads the bucket from settings on every request,
so the client is created inside mock_aws() and sees the bucket this fixture sets, not conftest's default.
"""

import boto3
import pytest
from botocore.exceptions import EndpointConnectionError
from moto import mock_aws

import photos
from conftest import DEMO_FARM, NORTH_BLOCK, assert_problem

BUCKET = "agropilot-photos-under-test"
REGION = "us-east-1"
KEY = f"{DEMO_FARM}/{NORTH_BLOCK}/photo"
URL = f"/v1/plots/{NORTH_BLOCK}/photo"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x01" * 64


@pytest.fixture
def s3(monkeypatch):
    """A fake, empty bucket, and the service configured to use it."""
    monkeypatch.setenv("AWS_S3_BUCKET", BUCKET)
    monkeypatch.setenv("AWS_REGION", REGION)
    with mock_aws():
        fake = boto3.client("s3", region_name=REGION)
        fake.create_bucket(Bucket=BUCKET)
        yield fake


def upload(client, data=PNG, content_type="image/png", url=URL):
    return client.post(url, files={"file": ("north.png", data, content_type)})


def keys(s3) -> list[str]:
    return [obj["Key"] for obj in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])]


# --- happy path ---

def test_upload_stores_the_file_under_farm_and_plot(client, s3):
    response = upload(client)
    assert response.status_code == 201, response.text
    assert response.json() == {"plot_id": NORTH_BLOCK, "key": KEY, "content_type": "image/png"}
    assert keys(s3) == [KEY]
    stored = s3.get_object(Bucket=BUCKET, Key=KEY)
    assert stored["Body"].read() == PNG
    assert stored["ContentType"] == "image/png"


def test_download_returns_the_stored_bytes(client, s3):
    upload(client)
    response = client.get(URL)
    assert response.status_code == 200
    assert response.content == PNG
    assert response.headers["content-type"] == "image/png"


def test_second_upload_replaces_the_photo(client, s3):
    upload(client)
    assert upload(client, JPEG, "image/jpeg").json()["content_type"] == "image/jpeg"
    assert keys(s3) == [KEY]
    assert s3.get_object(Bucket=BUCKET, Key=KEY)["Body"].read() == JPEG
    response = client.get(URL)
    assert (response.content, response.headers["content-type"]) == (JPEG, "image/jpeg")


# --- unknown plot, no photo ---

def test_upload_for_unknown_plot_is_404_and_stores_nothing(client, s3):
    assert_problem(upload(client, url="/v1/plots/nope/photo"), 404, "NOT_FOUND")
    assert keys(s3) == []


def test_download_for_unknown_plot_is_404(client, s3):
    assert_problem(client.get("/v1/plots/nope/photo"), 404, "NOT_FOUND")


def test_plot_without_photo_is_404(client, s3):
    body = assert_problem(client.get(URL), 404, "NOT_FOUND")
    assert "has no photo" in body["detail"]


# --- invalid file ---

@pytest.mark.parametrize(("data", "content_type", "detail"), [
    (b"hello", "text/plain", "content type must be one of"),
    (b"GIF89a", "image/gif", "content type must be one of"),
    (b"", "image/png", "must not be empty"),
    (b"\x00" * (photos.MAX_BYTES + 1), "image/png", "at most 5 MB"),
])
def test_invalid_file_is_422_and_stores_nothing(client, s3, data, content_type, detail):
    body = assert_problem(upload(client, data, content_type), 422, "VALIDATION")
    assert detail in body["detail"]
    assert keys(s3) == []
    assert_problem(client.get(URL), 404, "NOT_FOUND")


def test_file_of_exactly_5_mb_is_accepted(client, s3):
    assert upload(client, b"\x00" * photos.MAX_BYTES).status_code == 201
    assert s3.head_object(Bucket=BUCKET, Key=KEY)["ContentLength"] == photos.MAX_BYTES


def test_missing_file_field_is_422(client, s3):
    assert_problem(client.post(URL, data={"other": "x"}), 422, "VALIDATION")
    assert keys(s3) == []


# --- S3 failing: some from the fake bucket, the rest by replacing the client (as for a dead database) ---

def test_missing_bucket_is_503_and_records_nothing(client, s3):
    s3.delete_bucket(Bucket=BUCKET)
    body = assert_problem(upload(client), 503, "UNAVAILABLE")
    assert body["detail"] == "Photo storage unavailable"
    s3.create_bucket(Bucket=BUCKET)
    assert_problem(client.get(URL), 404, "NOT_FOUND")  # no row points at an object that was never written


def test_object_gone_from_bucket_is_503(client, s3):
    upload(client)
    s3.delete_object(Bucket=BUCKET, Key=KEY)
    assert_problem(client.get(URL), 503, "UNAVAILABLE")


class _UnreachableS3:
    def _fail(self, **_):
        raise EndpointConnectionError(endpoint_url=f"https://{BUCKET}.s3.amazonaws.com")

    put_object = get_object = _fail


def test_s3_unreachable_on_upload_is_503_and_records_nothing(client, s3, monkeypatch):
    monkeypatch.setattr(photos, "_s3", _UnreachableS3)
    assert_problem(upload(client), 503, "UNAVAILABLE")
    monkeypatch.undo()
    assert keys(s3) == []


def test_s3_unreachable_on_download_is_503(client, s3, monkeypatch):
    upload(client)
    monkeypatch.setattr(photos, "_s3", _UnreachableS3)
    assert_problem(client.get(URL), 503, "UNAVAILABLE")


def test_plot_deleted_during_upload_is_404(client, s3, race):
    race("INSERT INTO plot_photos", "DELETE FROM plots WHERE id = :id", {"id": NORTH_BLOCK})
    assert_problem(upload(client), 404, "NOT_FOUND")


# --- the guard itself ---

def test_tests_cannot_use_real_aws_credentials():
    # conftest's _no_real_aws: whatever is in ~/.aws or the shell, boto3 only ever sees the fake key.
    credentials = boto3.Session().get_credentials()
    assert credentials.access_key == "testing"
    assert boto3.Session().available_profiles == []

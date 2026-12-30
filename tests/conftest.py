import pytest


@pytest.fixture(autouse=True)
def _custom(request):
    if "hass" in request.fixturenames and "recorder_mock" not in request.fixturenames:
        request.getfixturevalue("enable_custom_integrations")

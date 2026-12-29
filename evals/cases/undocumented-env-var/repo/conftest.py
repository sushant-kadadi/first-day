import os


def pytest_configure(config):
    if os.environ.get("APP_ENV") != "test":
        raise RuntimeError("APP_ENV must be set to 'test' to run the test suite")

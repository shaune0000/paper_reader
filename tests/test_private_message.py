import logging

import pytest

import zulip_handler
from health import parse_admin_emails
from zulip_handler import handle_private_message

ADMINS = parse_admin_emails('admin@example.com')


def _dm(sender, others=1):
    recipients = ([{'email': 'bot@x'}, {'email': sender}]
                  + [{'email': f'o{i}@x'} for i in range(others - 1)])
    return {'type': 'private', 'sender_email': sender, 'display_recipient': recipients}


class FakeClient:
    def __init__(self):
        self.sent = []
        self.fail = False

    def send_message(self, request):
        if self.fail:
            raise ConnectionError('zulip down')
        self.sent.append(request)
        return {'result': 'success'}


@pytest.fixture
def fake_client(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(zulip_handler, 'zulip_client', client)
    monkeypatch.setattr(zulip_handler, 'build_status_report', lambda: 'REPORT')
    return client


def test_admin_gets_report_by_dm(fake_client):
    assert handle_private_message(_dm('Admin@Example.com'), 'bot@x', ADMINS) is True
    assert fake_client.sent == [{'type': 'private', 'to': ['Admin@Example.com'], 'content': 'REPORT'}]


def test_non_admin_gets_nothing_and_email_is_logged(fake_client, caplog):
    """Zulip 可能給 bot 假 email；log 要記下 bot 看到的 email，管理者才能據此修正設定。"""
    caplog.set_level(logging.INFO)

    assert handle_private_message(_dm('stranger@x'), 'bot@x', ADMINS) is False
    assert fake_client.sent == []
    assert 'stranger@x' in caplog.text


def test_group_dm_from_admin_gets_nothing(fake_client):
    assert handle_private_message(_dm('admin@example.com', others=2), 'bot@x', ADMINS) is False
    assert fake_client.sent == []


def test_report_failure_does_not_raise(fake_client, monkeypatch):
    def crash():
        raise RuntimeError('x')
    monkeypatch.setattr(zulip_handler, 'build_status_report', crash)

    assert handle_private_message(_dm('admin@example.com'), 'bot@x', ADMINS) is False
    assert fake_client.sent == []


def test_send_failure_does_not_raise(fake_client):
    fake_client.fail = True
    assert handle_private_message(_dm('admin@example.com'), 'bot@x', ADMINS) is False


def test_no_client_does_not_raise(monkeypatch):
    monkeypatch.setattr(zulip_handler, 'zulip_client', None)
    monkeypatch.setattr(zulip_handler, 'build_status_report', lambda: 'REPORT')
    assert handle_private_message(_dm('admin@example.com'), 'bot@x', ADMINS) is False

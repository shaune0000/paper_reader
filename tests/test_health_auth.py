from health import is_authorized_dm, parse_admin_emails

ADMINS = parse_admin_emails('admin@example.com')


def _dm(sender='Admin@Example.com', others=1):
    recipients = ([{'email': 'bot@x'}, {'email': sender}]
                  + [{'email': f'o{i}@x'} for i in range(others - 1)])
    return {'type': 'private', 'sender_email': sender, 'display_recipient': recipients}


def test_parse_admin_emails():
    assert parse_admin_emails(' A@x.com , b@Y.com,, ') == frozenset({'a@x.com', 'b@y.com'})
    assert parse_admin_emails(None) == frozenset()
    assert parse_admin_emails('') == frozenset()


def test_admin_one_to_one_dm_is_authorized():
    assert is_authorized_dm(_dm(), 'bot@x', ADMINS)


def test_non_admin_is_rejected():
    assert not is_authorized_dm(_dm('someone@x'), 'bot@x', ADMINS)


def test_no_admins_configured_rejects_everyone():
    assert not is_authorized_dm(_dm(), 'bot@x', frozenset())


def test_group_dm_with_admin_is_rejected():
    """群組私訊中有其他人，不可回覆以免狀態外洩。"""
    assert not is_authorized_dm(_dm(others=2), 'bot@x', ADMINS)


def test_stream_message_is_not_a_dm():
    msg = dict(_dm(), type='stream', display_recipient='Paper_Reader')
    assert not is_authorized_dm(msg, 'bot@x', ADMINS)


def test_bot_own_message_is_rejected():
    assert not is_authorized_dm(_dm('bot@x'), 'bot@x', parse_admin_emails('bot@x'))

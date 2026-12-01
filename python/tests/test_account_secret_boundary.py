from stitch_backend.domains.accounts.commands import _include_secrets_for_caller


def test_agent_never_gets_secrets_from_generic_account_listing():
    assert _include_secrets_for_caller({"_caller_role": "agent"}, True) is False
    assert _include_secrets_for_caller({"_caller_role": "agent"}, False) is False


def test_operator_secret_listing_choice_is_preserved():
    assert _include_secrets_for_caller({"_caller_role": "admin"}, True) is True
    assert _include_secrets_for_caller({"_caller_role": "admin"}, False) is False


def test_account_listing_is_secret_free_by_default():
    from stitch_backend.domains.accounts.schemas import ListAccountsRequest

    assert ListAccountsRequest.model_validate({}).include_secrets is False
    assert ListAccountsRequest.model_validate({"includeSecrets": True}).include_secrets is True

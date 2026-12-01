import pytest

from app.core.tasks import Claims
from app.i18n import AppError


def test_a_key_is_held_once_until_released():
    claims = Claims()
    claim = claims.claim(("scene", "a"), "prova", "error.scene.busy")
    with pytest.raises(AppError) as error:
        claims.claim(("scene", "a"), "prova", "error.scene.busy")
    assert (error.value.key, error.value.status_code) == ("error.scene.busy", 409)
    claim.release()
    with claims.claim(("scene", "a"), "prova", "error.scene.busy"):
        assert claims.holds(("scene", "a"))
    assert not claims.holds(("scene", "a"))


def test_an_exclusive_claim_needs_the_whole_campaign():
    claims = Claims()
    with claims.claim(("profile", "prova", "lia"), "prova", "error.profile.update_running"):
        with pytest.raises(AppError) as error:
            claims.claim(("campaign", "prova"), "prova", "error.campaign.operation_running", exclusive=True)
        assert error.value.key == "error.campaign.operation_running"
        claims.claim(("campaign", "altra"), "altra", "error.campaign.operation_running", exclusive=True).release()
    with claims.claim(("campaign", "prova"), "prova", "error.campaign.operation_running", exclusive=True):
        with pytest.raises(AppError) as error:
            claims.claim(("scene", "a"), "prova", "error.scene.busy")
        assert error.value.key == "error.campaign.busy"
        claims.claim(("scene", "b"), "altra", "error.scene.busy").release()

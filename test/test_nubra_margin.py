"""Nubra margin response: amounts arrive in paise and are returned in rupees."""

from broker.nubra.mapping.margin_data import parse_margin_response


def test_margin_amounts_are_converted_from_paise_to_rupees():
    reply = parse_margin_response(
        {
            "code": 1,
            "marginInfo": {"totalMargin": 19157814, "message": None},
            "brokerageInfo": {"totalChargesFloat": 8421.68},
            "totalFundsRequired": 19166235,
        }
    )

    assert reply == {
        "status": "success",
        "data": {
            "total_margin_required": 191662.35,
            "span_margin": 191578.14,
            "exposure_margin": 0.0,
            "total_charges": 84.22,
        },
    }


def test_a_charges_only_requirement_is_in_rupees():
    reply = parse_margin_response(
        {
            "code": 1,
            "marginInfo": {"totalMargin": 0},
            "brokerageInfo": {"totalChargesFloat": 13565.63879385},
            "totalFundsRequired": 13565,
        }
    )

    assert reply["data"]["total_margin_required"] == 135.65
    assert reply["data"]["total_charges"] == 135.66


def test_an_error_reply_is_still_an_error():
    reply = parse_margin_response({"code": 0, "error": "Orders cannot be placed from this IP address"})

    assert reply == {"status": "error", "message": "Orders cannot be placed from this IP address"}

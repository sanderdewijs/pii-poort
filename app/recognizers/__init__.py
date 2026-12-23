from app.recognizers.nl_address import DutchStreetAddressRecognizer
from app.recognizers.nl_bsn import DutchBSNRecognizer
from app.recognizers.nl_email import DutchEmailRecognizer
from app.recognizers.nl_iban import DutchIBANRecognizer
from app.recognizers.nl_kvk import DutchKVKRecognizer
from app.recognizers.nl_phone import DutchPhoneRecognizer
from app.recognizers.nl_polis import DutchPolisRecognizer
from app.recognizers.nl_postcode import DutchPostcodeRecognizer
from app.recognizers.nl_rsin import DutchRSINRecognizer

__all__ = [
    "DutchBSNRecognizer",
    "DutchEmailRecognizer",
    "DutchIBANRecognizer",
    "DutchKVKRecognizer",
    "DutchPhoneRecognizer",
    "DutchPolisRecognizer",
    "DutchPostcodeRecognizer",
    "DutchRSINRecognizer",
    "DutchStreetAddressRecognizer",
]

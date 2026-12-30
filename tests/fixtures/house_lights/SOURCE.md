# house-lights record

`hold-messages-record.json` is a generated record of house-lights' hold: the
message kinds with their fields and defaults, the limits, the holder names, the
refusal sentences, and the digests of the two files it was made from. It is
unchanged from the generator's output
(sha256 426718c682c16076e6b73ac5fd04e33ecfaf63ff15bcbfb9eebe7f826a2f8887).

`tests/test_hold_messages_agree.py` compares it with `spectra/engine_port/messages.py`.
To refresh it, run `python3 tools/hold_record.py --out <this file>` in a
house-lights checkout, put the new sha256 digest here, and run that test.

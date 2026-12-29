# house-lights snapshot

These two files are house-lights' copy of the hold's messages, read by
`git show` from house-lights at commit c65113a, unchanged:

- `engine/hold_messages.py` (sha256 d93c08d9f9691bb000a6217ab2b26f0ad9647a5e634efc25ad4b3c5316174df2)
- `engine/cover.py` (sha256 4ffda76a71ab31a99cfe633122828f3dc9a8a9f564b76625727d57e0d4bb6b01)

`tests/test_hold_messages_agree.py` compares them with `spectra/engine_port/messages.py`.
To refresh them, copy the two files from a house-lights checkout, put their new
sha256 digests here, and run that test.

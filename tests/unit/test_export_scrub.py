from scripts.export_debug import scrub


def test_scrub_removes_paths_user_and_host():
    log = (
        'File "/Users/kw/Documents/proj/app/x.py", line 1\n'
        "worker kws-MacBook-Air.local:43519 started\n"
        "home /Users/kw/.cache\n"
    )
    out = scrub(log, "/Users/kw/Documents/proj", "/Users/kw", "kws-MacBook-Air.local")
    assert "/Users/kw" not in out and "kws-MacBook" not in out
    assert "<repo>/app/x.py" in out and "<computer>:43519" in out and "<home>/.cache" in out

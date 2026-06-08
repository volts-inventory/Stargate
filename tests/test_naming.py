import os
import tempfile

from stargate import naming


def test_sanitize_strips_invalid_chars():
    assert naming.sanitize('foo/bar:baz?.txt') == 'foo bar baz .txt'


def test_sanitize_collapses_whitespace_and_trims():
    assert naming.sanitize('  a   b  ') == 'a b'


def test_sanitize_empty_fallback():
    assert naming.sanitize('') == 'Unclassifiable'
    assert naming.sanitize('   ') == 'Unclassifiable'


def test_sanitize_truncates_to_max_len():
    long = 'x' * 500
    assert len(naming.sanitize(long)) == naming.MAX_LEN


def test_unique_path_returns_input_when_free():
    with tempfile.TemporaryDirectory() as d:
        assert naming.unique_path(d, 'foo') == os.path.join(d, 'foo.pdf')


def test_unique_path_suffixes_on_collision():
    with tempfile.TemporaryDirectory() as d:
        open(os.path.join(d, 'foo.pdf'), 'w').close()
        open(os.path.join(d, 'foo (2).pdf'), 'w').close()
        assert naming.unique_path(d, 'foo') == os.path.join(d, 'foo (3).pdf')

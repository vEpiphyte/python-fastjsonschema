import pytest

from .utils import template_test, resolve_param_values_and_ids


def pytest_generate_tests(metafunc):
    param_values, param_ids = resolve_param_values_and_ids(
        schema_version='http://json-schema.org/draft-2019-09/schema',
        suite_dir='JSON-Schema-Test-Suite/tests/draft2019-09',
        # Advanced $recursiveRef cases involving dynamic destinations
        # across multiple in-scope anchored resources still don't fully
        # resolve. Track in a follow-up.
        ignore_tests=[
            'multiple dynamic paths to the $recursiveRef keyword',
            'dynamic $recursiveRef destination (not predictable at schema compile time)',
        ],
        ignored_suite_files=[
            # Optional.
            'ecmascript-regex.json',
            'float-overflow.json',
            'idn-hostname.json',
            'iri.json',
            'unknownKeyword.json',
            'date-time.json',
            'date.json',

            # TODO: fix formats
            'time.json',

            # TODO: fix ref
            'ref.json',
            'refRemote.json',
            'id.json',
            'cross-draft.json',

            # TODO: new stuff, not implemented yet
            'content.json',
            'defs.json',
            'vocabulary.json',
        ],
    )
    metafunc.parametrize(['schema_version', 'schema', 'data', 'is_valid'], param_values, ids=param_ids)


# Real test function to be used with parametrization by previous hook function.
test = template_test

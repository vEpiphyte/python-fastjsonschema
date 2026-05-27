import pytest

from .utils import template_test, resolve_param_values_and_ids


def pytest_generate_tests(metafunc):
    param_values, param_ids = resolve_param_values_and_ids(
        schema_version='https://json-schema.org/draft/2020-12/schema',
        suite_dir='JSON-Schema-Test-Suite/tests/draft2020-12',
        # Advanced $dynamicRef cases involving multi-resource dynamic
        # scope walks across remote refs and detached anchors still
        # don't fully resolve. Track in a follow-up.
        ignore_tests=[
            'A $dynamicRef resolves to the first $dynamicAnchor still in scope that is encountered when the schema is evaluated',
            "A $dynamicRef with intermediate scopes that don't include a matching $dynamicAnchor does not affect dynamic scope resolution",
            'A $dynamicRef that initially resolves to a schema with a matching $dynamicAnchor resolves to the first $dynamicAnchor in the dynamic scope',
            'multiple dynamic paths to the $dynamicRef keyword',
            'after leaving a dynamic scope, it is not used by a $dynamicRef',
            'strict-tree schema, guards against misspelled properties',
            'tests for implementation dynamic anchor and reference link',
            '$ref and $dynamicAnchor are independent of order - $defs first',
            '$ref and $dynamicAnchor are independent of order - $ref first',
            '$ref to $dynamicRef finds detached $dynamicAnchor',
            'unevaluatedProperties with $dynamicRef',
            'unevaluatedItems with $dynamicRef',
        ],
        ignored_suite_files=[
            # Optional / format-related.
            'ecmascript-regex.json',
            'float-overflow.json',
            'idn-hostname.json',
            'iri.json',
            'unknownKeyword.json',
            'date-time.json',
            'date.json',
            'email.json',
            # Format keyword is annotation-only by default in 2020-12; needs Layer 9.
            'format.json',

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

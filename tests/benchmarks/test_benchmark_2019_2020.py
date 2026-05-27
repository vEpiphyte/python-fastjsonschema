"""
Benchmark coverage for JSON Schema draft 2019-09 and 2020-12 keywords.

Each benchmark group exercises one of the harder new features: split
``dependencies``, ``contains`` + ``minContains``/``maxContains``, the
``prefixItems`` + ``items`` 2020-12 form, ``unevaluatedProperties`` /
``unevaluatedItems`` (with and without the annotation-tracking fast path),
and dynamic refs.

Each compiled validator lives at module scope so compile cost is paid once
and not measured per iteration; runtime cost is what we want here. A
separate compile-time group measures generator throughput.
"""
import pytest

import fastjsonschema


# ---------------------------------------------------------------------------
# Shared data variants
# ---------------------------------------------------------------------------

OK = 'ok'
BAD = 'bad'


# ---------------------------------------------------------------------------
# 1. dependentRequired / dependentSchemas
# ---------------------------------------------------------------------------

DEPENDENTS_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2019-09/schema',
    'type': 'object',
    'properties': {
        'name': {'type': 'string'},
        'credit_card': {'type': 'string'},
        'billing_address': {'type': 'string'},
        'shipping_address': {'type': 'string'},
    },
    'dependentRequired': {
        'credit_card': ['billing_address'],
    },
    'dependentSchemas': {
        'shipping_address': {
            'required': ['name'],
        },
    },
}
dependents_validate = fastjsonschema.compile(DEPENDENTS_SCHEMA)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    {'name': 'a'},
    {'name': 'a', 'credit_card': 'x', 'billing_address': 'y'},
    {'name': 'a', 'shipping_address': 'z'},
))
def test_benchmark_dependents_ok(benchmark, value):
    @benchmark
    def f():
        dependents_validate(value)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    {'credit_card': 'x'},
    {'shipping_address': 'z'},
))
def test_benchmark_dependents_bad(benchmark, value):
    @benchmark
    def f():
        try:
            dependents_validate(value)
        except fastjsonschema.JsonSchemaValueException:
            pass
        else:
            pytest.fail('exception not raised')


# ---------------------------------------------------------------------------
# 2. contains + minContains / maxContains
# ---------------------------------------------------------------------------

CONTAINS_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2019-09/schema',
    'type': 'array',
    'contains': {'type': 'integer'},
    'minContains': 2,
    'maxContains': 5,
}
contains_validate = fastjsonschema.compile(CONTAINS_SCHEMA)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    [1, 2, 'x'],
    [1, 2, 3, 'x', 'y'],
    [1, 'a', 2, 'b', 3],
))
def test_benchmark_contains_ok(benchmark, value):
    @benchmark
    def f():
        contains_validate(value)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    [1, 'x'],
    [1, 2, 3, 4, 5, 6],
    ['a', 'b', 'c'],
))
def test_benchmark_contains_bad(benchmark, value):
    @benchmark
    def f():
        try:
            contains_validate(value)
        except fastjsonschema.JsonSchemaValueException:
            pass
        else:
            pytest.fail('exception not raised')


# ---------------------------------------------------------------------------
# 3. prefixItems + items (2020-12)
# ---------------------------------------------------------------------------

PREFIX_ITEMS_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2020-12/schema',
    'type': 'array',
    'prefixItems': [
        {'type': 'integer'},
        {'type': 'string'},
        {'type': 'boolean'},
    ],
    'items': {'type': 'number'},
}
prefix_items_validate = fastjsonschema.compile(PREFIX_ITEMS_SCHEMA)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    [1, 'a', True],
    [1, 'a', True, 2.0],
    [1, 'a', True, 2.0, 3.0, 4],
))
def test_benchmark_prefix_items_ok(benchmark, value):
    @benchmark
    def f():
        prefix_items_validate(value)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    ['x', 'a', True],
    [1, 'a', True, 'not-a-number'],
    [1, 1, True],
))
def test_benchmark_prefix_items_bad(benchmark, value):
    @benchmark
    def f():
        try:
            prefix_items_validate(value)
        except fastjsonschema.JsonSchemaValueException:
            pass
        else:
            pytest.fail('exception not raised')


# ---------------------------------------------------------------------------
# 4. unevaluatedProperties WITH annotation tracking enabled
# ---------------------------------------------------------------------------

UNEV_PROPS_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2019-09/schema',
    'type': 'object',
    'properties': {
        'name': {'type': 'string'},
    },
    'patternProperties': {
        '^x-': {'type': 'integer'},
    },
    'allOf': [
        {'properties': {'age': {'type': 'integer'}}},
    ],
    'unevaluatedProperties': False,
}
unev_props_validate = fastjsonschema.compile(UNEV_PROPS_SCHEMA)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    {'name': 'a', 'x-foo': 1, 'age': 30},
    {'name': 'a'},
    {'x-a': 1, 'x-b': 2, 'age': 25},
))
def test_benchmark_unev_props_ok(benchmark, value):
    @benchmark
    def f():
        unev_props_validate(value)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    {'name': 'a', 'extra': 'oops'},
    {'unknown': 1},
))
def test_benchmark_unev_props_bad(benchmark, value):
    @benchmark
    def f():
        try:
            unev_props_validate(value)
        except fastjsonschema.JsonSchemaValueException:
            pass
        else:
            pytest.fail('exception not raised')


# ---------------------------------------------------------------------------
# 5. unevaluatedItems with prefixItems + contains
# ---------------------------------------------------------------------------

UNEV_ITEMS_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2020-12/schema',
    'type': 'array',
    'prefixItems': [
        {'type': 'integer'},
        {'type': 'string'},
    ],
    'contains': {'const': 'special'},
    'unevaluatedItems': False,
}
unev_items_validate = fastjsonschema.compile(UNEV_ITEMS_SCHEMA)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    [1, 'a', 'special'],
    [1, 'a', 'special', 'special'],
))
def test_benchmark_unev_items_ok(benchmark, value):
    @benchmark
    def f():
        unev_items_validate(value)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    [1, 'a', 'special', 'extra'],
    [1, 'a'],
))
def test_benchmark_unev_items_bad(benchmark, value):
    @benchmark
    def f():
        try:
            unev_items_validate(value)
        except fastjsonschema.JsonSchemaValueException:
            pass
        else:
            pytest.fail('exception not raised')


# ---------------------------------------------------------------------------
# 6. Same-shape schema WITHOUT unevaluatedProperties (no-regression control)
#
#    This validates that the annotation-tracking pre-pass keeps the fast
#    path at parity with current performance when the keyword is not used.
# ---------------------------------------------------------------------------

NO_UNEV_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2019-09/schema',
    'type': 'object',
    'properties': {
        'name': {'type': 'string'},
    },
    'patternProperties': {
        '^x-': {'type': 'integer'},
    },
    'allOf': [
        {'properties': {'age': {'type': 'integer'}}},
    ],
    # No unevaluatedProperties -> annotation tracking should NOT engage.
}
no_unev_validate = fastjsonschema.compile(NO_UNEV_SCHEMA)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    {'name': 'a', 'x-foo': 1, 'age': 30},
    {'name': 'a'},
    {'x-a': 1, 'x-b': 2, 'age': 25},
))
def test_benchmark_no_unev_props_ok(benchmark, value):
    @benchmark
    def f():
        no_unev_validate(value)


# ---------------------------------------------------------------------------
# 7. $dynamicRef tree (2020-12)
# ---------------------------------------------------------------------------

DYNAMIC_REF_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2020-12/schema',
    '$id': 'https://example.com/dyn-tree',
    '$dynamicAnchor': 'node',
    'type': 'object',
    'properties': {
        'name': {'type': 'string'},
        'children': {
            'type': 'array',
            'items': {'$dynamicRef': '#node'},
        },
    },
    'required': ['name'],
}
dynamic_ref_validate = fastjsonschema.compile(DYNAMIC_REF_SCHEMA)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    {'name': 'root'},
    {'name': 'root', 'children': [{'name': 'leaf'}]},
    {
        'name': 'root',
        'children': [
            {'name': 'a', 'children': [{'name': 'a1'}, {'name': 'a2'}]},
            {'name': 'b'},
        ],
    },
))
def test_benchmark_dynamic_ref_ok(benchmark, value):
    @benchmark
    def f():
        dynamic_ref_validate(value)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    {'children': [{'name': 'leaf'}]},  # missing required name
    {'name': 'r', 'children': [{'name': 1}]},  # wrong type
))
def test_benchmark_dynamic_ref_bad(benchmark, value):
    @benchmark
    def f():
        try:
            dynamic_ref_validate(value)
        except fastjsonschema.JsonSchemaValueException:
            pass
        else:
            pytest.fail('exception not raised')


# ---------------------------------------------------------------------------
# 8. $recursiveRef tree (2019-09)
# ---------------------------------------------------------------------------

RECURSIVE_REF_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2019-09/schema',
    '$id': 'https://example.com/rec-tree',
    '$recursiveAnchor': True,
    'type': 'object',
    'properties': {
        'name': {'type': 'string'},
        'children': {
            'type': 'array',
            'items': {'$recursiveRef': '#'},
        },
    },
    'required': ['name'],
}
recursive_ref_validate = fastjsonschema.compile(RECURSIVE_REF_SCHEMA)


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('value', (
    {'name': 'root'},
    {'name': 'root', 'children': [{'name': 'leaf'}]},
    {
        'name': 'root',
        'children': [
            {'name': 'a', 'children': [{'name': 'a1'}]},
            {'name': 'b'},
        ],
    },
))
def test_benchmark_recursive_ref_ok(benchmark, value):
    @benchmark
    def f():
        recursive_ref_validate(value)


# ---------------------------------------------------------------------------
# 9. Compile-time cost for the larger schemas above.
#
#    These rebuild the validator on every iteration, exercising the code
#    generator (including the annotation-tracking pre-pass and dyn-scope
#    emission). Useful when judging the cost of newer features for users
#    who compile many schemas.
# ---------------------------------------------------------------------------

COMPILE_TIME_SCHEMAS = [
    ('unev_props_2019', UNEV_PROPS_SCHEMA),
    ('unev_items_2020', UNEV_ITEMS_SCHEMA),
    ('dynamic_ref_2020', DYNAMIC_REF_SCHEMA),
    ('recursive_ref_2019', RECURSIVE_REF_SCHEMA),
    ('prefix_items_2020', PREFIX_ITEMS_SCHEMA),
    ('no_unev_control_2019', NO_UNEV_SCHEMA),
]


@pytest.mark.benchmark(min_rounds=20)
@pytest.mark.parametrize('name,schema', COMPILE_TIME_SCHEMAS, ids=[n for n, _ in COMPILE_TIME_SCHEMAS])
def test_benchmark_compile(benchmark, name, schema):
    @benchmark
    def f():
        fastjsonschema.compile(schema)

from .draft07 import CodeGeneratorDraft07
from .exceptions import JsonSchemaDefinitionException


class CodeGeneratorDraft2019(CodeGeneratorDraft07):
    # 2019-09 removed the "$ref overrides siblings" rule from earlier drafts.
    _ref_overrides_siblings = False

    # Per 2019-09 spec, ``format`` is annotation-only by default. Users can
    # restore the older "assert" behavior with ``use_formats=True``.
    _default_assert_formats = False

    # Keywords that trigger annotation tracking. Their handlers run after
    # all applicators in the dispatch order.
    _annotation_consumers = frozenset(('unevaluatedProperties', 'unevaluatedItems'))

    # Keywords that require dynamic-scope tracking through generated funcs.
    _dyn_ref_consumers = frozenset(('$recursiveRef', '$recursiveAnchor'))

    FORMAT_REGEXS = dict(CodeGeneratorDraft07.FORMAT_REGEXS, **{
        'uuid': r'^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\Z',
        # ISO 8601 duration from RFC 3339 Appendix A
        'duration': (
            r'^P(?!$)'
            r'(?:'
            r'[0-9]+W'
            r'|(?:[0-9]+Y)?(?:[0-9]+M)?(?:[0-9]+D)?(?:T(?=[0-9])(?:[0-9]+H)?(?:[0-9]+M)?(?:[0-9]+S)?)?'
            r')\Z'
        ),
    })

    def __init__(
        self,
        definition,
        resolver=None,
        formats={},
        use_default=True,
        use_formats=True,
        detailed_exceptions=True,
        fast_fail=True,
    ):
        super().__init__(definition, resolver, formats, use_default, use_formats, detailed_exceptions, fast_fail)
        self._json_keywords_to_function.update((
            ('dependentRequired', self.generate_dependent_required),
            ('dependentSchemas', self.generate_dependent_schemas),
            ('minContains', self.generate_min_contains),
            ('maxContains', self.generate_max_contains),
            ('$recursiveRef', self.generate_recursive_ref),
            # ``unevaluated*`` must run after every other applicator and
            # property/item keyword so the evaluated-set is fully populated.
            ('unevaluatedItems', self.generate_unevaluated_items),
            ('unevaluatedProperties', self.generate_unevaluated_properties),
        ))

    def generate_dependent_required(self):
        """
        Each entry maps a property to a list of property names that must
        also be present when that property is.

        .. code-block:: python

            {
                'dependentRequired': {
                    'bar': ['foo'],
                },
            }
        """
        dependent_required = self._definition['dependentRequired']
        if not isinstance(dependent_required, dict):
            raise JsonSchemaDefinitionException('dependentRequired must be an object')

        self.create_variable_is_dict()
        with self.l('if {variable}_is_dict:'):
            is_empty = True
            for key, values in dependent_required.items():
                if not isinstance(values, (list, tuple)):
                    raise JsonSchemaDefinitionException(
                        'dependentRequired["{}"] must be an array of property names'.format(key)
                    )
                if not values:
                    continue
                is_empty = False
                with self.l('if "{}" in {variable}:', self.e(key)):
                    for value in values:
                        with self.l('if "{}" not in {variable}:', self.e(value)):
                            self.exc(
                                '{name} missing dependency {} for {}',
                                self.e(value), self.e(key), rule='dependentRequired',
                            )

            if is_empty:
                self.l('pass')

    def generate_dependent_schemas(self):
        """
        Each entry maps a property to a subschema that the whole object
        must validate against when that property is present.

        .. code-block:: python

            {
                'dependentSchemas': {
                    'bar': {'required': ['foo']},
                },
            }
        """
        dependent_schemas = self._definition['dependentSchemas']
        if not isinstance(dependent_schemas, dict):
            raise JsonSchemaDefinitionException('dependentSchemas must be an object')

        self.create_variable_is_dict()
        with self.l('if {variable}_is_dict:'):
            is_empty = True
            for key, subschema in dependent_schemas.items():
                if subschema is True or subschema == {}:
                    continue
                if subschema is False:
                    is_empty = False
                    with self.l('if "{}" in {variable}:', self.e(key)):
                        self.exc('{name} must not contain {} property', self.e(key), rule='dependentSchemas')
                    continue
                is_empty = False
                with self.l('if "{}" in {variable}:', self.e(key)):
                    code_len = len(self._code)
                    self.generate_func_code_block(
                        subschema, self._variable, self._variable_name, clear_variables=True,
                    )
                    if len(self._code) == code_len:
                        self.l('pass')
            if is_empty:
                self.l('pass')

    def generate_min_contains(self):
        """
        Lower bound for the number of items in an array that match the
        ``contains`` subschema. ``minContains: 0`` makes a bare ``contains``
        pass even when no items match.

        Relies on the match count emitted by ``generate_contains``; if
        ``contains`` isn't in the schema, the spec says ``minContains`` is
        ignored.
        """
        if 'contains' not in self._definition:
            return
        min_contains = self._definition['minContains']
        if not isinstance(min_contains, (int, float)) or isinstance(min_contains, bool) or min_contains < 0:
            raise JsonSchemaDefinitionException('minContains must be a non-negative number')
        if min_contains == 0:
            # 0 is the trivial lower bound; nothing to check.
            return
        self.create_variable_is_list()
        with self.l('if {variable}_is_list:'):
            with self.l('if {variable}_contains_count < {minContains}:'):
                self.exc(
                    '{name} must contain at least {minContains} items matching contains',
                    rule='minContains',
                )

    def generate_max_contains(self):
        """
        Upper bound for the number of items matching ``contains``. Has no
        effect if ``contains`` isn't in the schema.
        """
        if 'contains' not in self._definition:
            return
        max_contains = self._definition['maxContains']
        if not isinstance(max_contains, (int, float)) or isinstance(max_contains, bool) or max_contains < 0:
            raise JsonSchemaDefinitionException('maxContains must be a non-negative number')
        self.create_variable_is_list()
        with self.l('if {variable}_is_list:'):
            with self.l('if {variable}_contains_count > {maxContains}:'):
                self.exc(
                    '{name} must contain at most {maxContains} items matching contains',
                    rule='maxContains',
                )

    def generate_recursive_ref(self):
        """
        Draft 2019-09 ``$recursiveRef`` resolves like ``$ref`` unless the
        statically resolved target's resource declares ``$recursiveAnchor:
        true``. In that case re-anchor to the OUTERMOST resource in the
        dynamic scope that also declares ``$recursiveAnchor: true``.
        """
        # Statically resolve to find the would-be target resource URI.
        with self._resolver.in_scope(self._definition['$recursiveRef']):
            static_uri = self._resolver.get_uri()
            static_name = self._resolver.get_scope_name()
            if static_uri not in self._validation_functions_done:
                self._needed_validation_functions[static_uri] = static_name
        # The fragment may be a path or anchor; for ``$recursiveRef`` the
        # spec only mandates ``"#"`` but we accept any ref form.
        # Extract the resource URI (no fragment) for dynamic dispatch.
        static_resource = static_uri.split('#', 1)[0]

        assert self._variable_name.startswith('data')
        path = self._variable_name[4:]
        name_arg = '(name_prefix or "data") + "{}"'.format(path)
        if '{' in name_arg:
            name_arg = name_arg + '.format(**locals())'

        # Pick the right target at runtime: outermost recursively-anchored
        # resource on the dynamic scope if the static target is itself
        # recursively-anchored; else the static target.
        self.l('_dyn_target = {!r}', static_name)
        with self.l('if {!r} in _DYN_RECURSIVE:', static_resource):
            with self.l('for _dyn_uri in _dyn_scope:'):
                with self.l('if _dyn_uri in _DYN_RECURSIVE:'):
                    self.l('_dyn_target = _DYN_VALIDATORS[_dyn_uri]')
                    self.l('break')
        if self._track_annotations:
            self.l(
                'globals()[_dyn_target]({variable}, custom_formats, {name_arg},'
                ' _ev_keys={variable}__evaluated_keys,'
                ' _ev_idxs={variable}__evaluated_indices,'
                ' _dyn_scope=_dyn_scope)',
                name_arg=name_arg,
            )
        else:
            self.l(
                'globals()[_dyn_target]({variable}, custom_formats, {name_arg},'
                ' _dyn_scope=_dyn_scope)',
                name_arg=name_arg,
            )

    def generate_unevaluated_properties(self):
        """
        Validate object properties not "evaluated" by any sibling or
        in-scope applicator. Relies on the evaluated-keys set populated
        by ``properties`` / ``patternProperties`` / ``additionalProperties``
        / ``$ref`` / ``allOf`` / ``anyOf`` / ``oneOf`` / ``if-then-else``.
        """
        unev = self._definition['unevaluatedProperties']
        self.create_variable_is_dict()
        with self.l('if {variable}_is_dict:'):
            if unev is True:
                # ``true`` matches everything: every property is now
                # considered evaluated by this keyword.
                self.l('{variable}__evaluated_keys.update({variable}.keys())')
                return
            self.l(
                '{variable}__unevaluated_keys = '
                'set({variable}.keys()) - {variable}__evaluated_keys'
            )
            if unev is False:
                with self.l('if {variable}__unevaluated_keys:'):
                    self.exc(
                        '{name} must not contain "+str({variable}__unevaluated_keys)+" unevaluated properties',
                        rule='unevaluatedProperties',
                    )
            else:
                with self.l('for {variable}__ukey in {variable}__unevaluated_keys:'):
                    self.l('{variable}__uval = {variable}[{variable}__ukey]')
                    count = self.generate_func_code_block(
                        unev,
                        '{}__uval'.format(self._variable),
                        '{}.{{{}__ukey}}'.format(self._variable_name, self._variable),
                        clear_variables=True,
                    )
                    if not count:
                        self.l('pass')
                # All previously unevaluated keys are now evaluated.
                self.l('{variable}__evaluated_keys.update({variable}__unevaluated_keys)')

    def generate_unevaluated_items(self):
        """
        Validate array items not evaluated by ``items`` / ``prefixItems`` /
        ``contains`` / in-scope applicators.
        """
        unev = self._definition['unevaluatedItems']
        self.create_variable_is_list()
        with self.l('if {variable}_is_list:'):
            self.create_variable_with_length()
            if unev is True:
                self.l('{variable}__evaluated_indices.update(range({variable}_len))')
                return
            self.l(
                '{variable}__unevaluated_indices = '
                'set(range({variable}_len)) - {variable}__evaluated_indices'
            )
            if unev is False:
                with self.l('if {variable}__unevaluated_indices:'):
                    self.exc(
                        '{name} must not contain "+str(sorted({variable}__unevaluated_indices))+" unevaluated items',
                        rule='unevaluatedItems',
                    )
            else:
                with self.l('for {variable}__uidx in {variable}__unevaluated_indices:'):
                    self.l('{variable}__uval = {variable}[{variable}__uidx]')
                    count = self.generate_func_code_block(
                        unev,
                        '{}__uval'.format(self._variable),
                        '{}[{{{}__uidx}}]'.format(self._variable_name, self._variable),
                        clear_variables=True,
                    )
                    if not count:
                        self.l('pass')
                self.l('{variable}__evaluated_indices.update({variable}__unevaluated_indices)')

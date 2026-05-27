from urllib.parse import urldefrag

from .draft2019 import CodeGeneratorDraft2019
from .exceptions import JsonSchemaDefinitionException


class CodeGeneratorDraft202012(CodeGeneratorDraft2019):
    # 2020-12 keeps no-sibling-suppression for $ref.
    # Dynamic refs use $dynamicRef / $dynamicAnchor instead of $recursive*.
    _dyn_ref_consumers = frozenset(('$dynamicRef', '$dynamicAnchor'))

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
        super().__init__(
            definition, resolver, formats, use_default, use_formats, detailed_exceptions, fast_fail,
        )
        # Drop the 2019-09 ``$recursiveRef`` and add ``$dynamicRef`` instead.
        self._json_keywords_to_function.pop('$recursiveRef', None)
        # Insert ``prefixItems`` before ``items`` and re-bind ``items`` to
        # the 2020-12 schema-only form. ``additionalItems`` is removed.
        new_keywords = []
        for key, func in self._json_keywords_to_function.items():
            if key == 'items':
                new_keywords.append(('prefixItems', self.generate_prefix_items))
                new_keywords.append(('items', self.generate_items_2020))
            else:
                new_keywords.append((key, func))
        self._json_keywords_to_function.clear()
        self._json_keywords_to_function.update(new_keywords)
        self._json_keywords_to_function['$dynamicRef'] = self.generate_dynamic_ref
        # ``unevaluated*`` must remain last; re-insert.
        for key in ('unevaluatedItems', 'unevaluatedProperties'):
            if key in self._json_keywords_to_function:
                func = self._json_keywords_to_function.pop(key)
                self._json_keywords_to_function[key] = func

    def generate_dynamic_ref(self):
        """
        Draft 2020-12 ``$dynamicRef``. If the statically resolved target
        sits at a ``$dynamicAnchor`` of some name, walk the dynamic scope
        outermost-in for an outer resource also declaring that anchor name
        and re-dispatch there.
        """
        ref = self._definition['$dynamicRef']
        with self._resolver.in_scope(ref):
            static_uri = self._resolver.get_uri()
            static_name = self._resolver.get_scope_name()
            if static_uri not in self._validation_functions_done:
                self._needed_validation_functions[static_uri] = static_name
        _, fragment = urldefrag(ref)

        assert self._variable_name.startswith('data')
        path = self._variable_name[4:]
        name_arg = '(name_prefix or "data") + "{}"'.format(path)
        if '{' in name_arg:
            name_arg = name_arg + '.format(**locals())'

        # If the ref's fragment matches a dynamic anchor name in some
        # resource on the dynamic scope, re-anchor.
        self.l('_dyn_target = {!r}', static_name)
        if fragment and not fragment.startswith('/'):
            self.l('_dyn_name = {!r}', fragment)
            with self.l('for _dyn_uri in _dyn_scope:'):
                with self.l('if _dyn_name in _DYN_ANCHORS.get(_dyn_uri, {{}}):'):
                    self.l('_dyn_target = _DYN_VALIDATORS.get(_DYN_ANCHORS[_dyn_uri][_dyn_name], _dyn_target)')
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

    def generate_prefix_items(self):
        """
        ``prefixItems`` is the 2020-12 array-of-schemas form: element ``i``
        validates against ``prefixItems[i]``. ``items`` (the keyword) only
        applies to indices beyond this prefix.
        """
        prefix = self._definition['prefixItems']
        if not isinstance(prefix, list):
            raise JsonSchemaDefinitionException('prefixItems must be an array of schemas')
        self.create_variable_is_list()
        with self.l('if {variable}_is_list:'):
            self.create_variable_with_length()
            for idx, item_definition in enumerate(prefix):
                with self.l('if {variable}_len > {}:', idx):
                    if self._track_annotations:
                        self.l('{variable}__evaluated_indices.add({})', idx)
                    self.l('{variable}__{0} = {variable}[{0}]', idx)
                    self.generate_func_code_block(
                        item_definition,
                        '{}__{}'.format(self._variable, idx),
                        '{}[{}]'.format(self._variable_name, idx),
                    )

    def generate_items_2020(self):
        """
        Schema-only ``items`` (2020-12): applies to indices beyond any
        ``prefixItems``. The array form is reserved for ``prefixItems``
        and rejected here.
        """
        items_definition = self._definition['items']
        if isinstance(items_definition, list):
            raise JsonSchemaDefinitionException(
                'items must be a schema in draft 2020-12; use prefixItems for an array of schemas'
            )
        prefix_len = len(self._definition.get('prefixItems', []))

        if items_definition is True:
            if self._track_annotations:
                self.create_variable_is_list()
                with self.l('if {variable}_is_list:'):
                    self.create_variable_with_length()
                    if prefix_len:
                        self.l('{variable}__evaluated_indices.update(range({0}, {variable}_len))', prefix_len)
                    else:
                        self.l('{variable}__evaluated_indices.update(range({variable}_len))')
            return

        self.create_variable_is_list()
        with self.l('if {variable}_is_list:'):
            self.create_variable_with_length()
            if items_definition is False:
                with self.l('if {variable}_len > {}:', prefix_len):
                    self.exc('{name} must not contain items beyond prefixItems', rule='items')
                return
            with self.l('for {variable}_x, {variable}_item in enumerate({variable}[{0}:], {0}):', prefix_len):
                if self._track_annotations:
                    self.l('{variable}__evaluated_indices.add({variable}_x)')
                count = self.generate_func_code_block(
                    items_definition,
                    '{}_item'.format(self._variable),
                    '{}[{{{}_x}}]'.format(self._variable_name, self._variable),
                )
                if not count:
                    self.l('pass')

from collections import OrderedDict
from decimal import Decimal
import contextlib
import re

from .exceptions import JsonSchemaValueException, JsonSchemaValuesException, JsonSchemaDefinitionException
from .indent import indent
from .ref_resolver import RefResolver, get_id, normalize


def enforce_list(variable):
    if isinstance(variable, list):
        return variable
    return [variable]


# pylint: disable=too-many-instance-attributes,too-many-public-methods
class CodeGenerator:
    """
    This class is not supposed to be used directly. Anything
    inside of this class can be changed without noticing.

    This class generates code of validation function from JSON
    schema object as string. Example:

    .. code-block:: python

        CodeGenerator(json_schema_definition).func_code
    """

    INDENT = 4  # spaces

    # Up through draft-07, a ``$ref`` in a schema object suppresses any
    # sibling keywords. Drafts 2019-09+ removed that rule: siblings are
    # validated alongside the referenced schema. Per-draft subclasses set
    # this to ``False`` to get the newer semantics.
    _ref_overrides_siblings = True

    # Set of keywords that, when present anywhere in a schema, require
    # annotation tracking (used to power ``unevaluatedProperties`` /
    # ``unevaluatedItems``). Subclasses extend this.
    _annotation_consumers = frozenset()

    # Keywords that trigger dynamic-scope tracking through the generated
    # functions (drafts 2019-09 ``$recursiveRef`` / ``$recursiveAnchor`` and
    # 2020-12 ``$dynamicRef`` / ``$dynamicAnchor``). Subclasses extend this.
    _dyn_ref_consumers = frozenset()

    def __init__(self, definition, resolver=None, detailed_exceptions=True, fast_fail=True):
        self._code = []
        self._compile_regexps = {}
        self._custom_formats = {}
        self._detailed_exceptions = detailed_exceptions
        self._fast_fail = fast_fail

        # Any extra library should be here to be imported only once.
        # Lines are imports to be printed in the file and objects
        # key-value pair to pass to compile function directly.
        self._extra_imports_lines = [
            "from decimal import Decimal",
        ]
        self._extra_imports_objects = {
            "Decimal": Decimal,
        }

        self._variables = set()
        self._indent = 0
        self._indent_last_line = None
        self._variable = None
        self._variable_name = None
        self._root_definition = definition
        self._definition = None

        # map schema URIs to validation function names for functions
        # that are not yet generated, but need to be generated
        self._needed_validation_functions = {}
        # validation function names that are already done
        self._validation_functions_done = set()

        if resolver is None:
            resolver = RefResolver.from_schema(definition, store={})
        self._resolver = resolver

        # add main function to `self._needed_validation_functions`
        self._needed_validation_functions[self._resolver.get_uri()] = self._resolver.get_scope_name()

        self._json_keywords_to_function = OrderedDict()

        # Decide whether to emit annotation-tracking code based on a pre-pass
        # over the root schema. When nothing in the schema needs
        # ``unevaluated*`` annotations, the generator stays on the fast path.
        self._track_annotations = self._uses_annotation_consumers(definition)
        # Variable names whose ``__evaluated_keys`` / ``__evaluated_indices``
        # sets have already been initialized in the current function. Reset
        # at every ``generate_validation_function``.
        self._annotation_vars_seen = set()
        # Monotonic counter used to give nested applicator scopes unique
        # ``__saved_keys_N`` / ``__saved_idxs_N`` variable names.
        self._annotation_scope_counter = 0
        # Dynamic-ref tracking: enabled when the schema contains any of
        # ``$recursiveRef`` / ``$recursiveAnchor`` / ``$dynamicRef`` /
        # ``$dynamicAnchor``. When False, no dyn-scope plumbing is emitted.
        self._track_dyn_refs = (
            bool(self._dyn_ref_consumers)
            and self._scan_for_keys(definition, self._dyn_ref_consumers, set())
        )
        # Map of resource URI -> generated validator name. Built up during
        # ``generate_validation_function``; used by dynamic-ref dispatch.
        self._uri_to_validator = {}
        # Resource URI of the function currently being generated. Set by
        # ``generate_validation_function``.
        self._current_resource_uri = ''

    def _uses_annotation_consumers(self, definition):
        if not self._annotation_consumers:
            return False
        return self._scan_for_keys(definition, self._annotation_consumers, set())

    def _scan_for_keys(self, node, keys, seen):
        node_id = id(node)
        if node_id in seen:
            return False
        if isinstance(node, dict):
            seen.add(node_id)
            for k, v in node.items():
                if k in keys:
                    return True
                if isinstance(v, (dict, list)):
                    if self._scan_for_keys(v, keys, seen):
                        return True
        elif isinstance(node, list):
            seen.add(node_id)
            for item in node:
                if isinstance(item, (dict, list)):
                    if self._scan_for_keys(item, keys, seen):
                        return True
        return False

    @property
    def func_code(self):
        """
        Returns generated code of whole validation function as string.
        """
        self._generate_func_code()

        return '\n'.join(self._code)

    @property
    def global_state(self):
        """
        Returns global variables for generating function from ``func_code``. Includes
        compiled regular expressions and imports, so it does not have to do it every
        time when validation function is called.
        """
        self._generate_func_code()

        state = dict(
            **self._extra_imports_objects,
            REGEX_PATTERNS=self._compile_regexps,
            re=re,
            JsonSchemaValueException=JsonSchemaValueException,
            JsonSchemaValuesException=JsonSchemaValuesException,
        )
        if self._track_dyn_refs:
            state['_DYN_RECURSIVE'] = self._resolver.recursive_anchors
            state['_DYN_ANCHORS'] = self._resolver.dynamic_anchors
            state['_DYN_VALIDATORS'] = self._uri_to_validator
        return state

    @property
    def global_state_code(self):
        """
        Returns global variables for generating function from ``func_code`` as code.
        Includes compiled regular expressions and imports.
        """
        self._generate_func_code()

        lines = list(self._extra_imports_lines)
        if self._compile_regexps:
            lines.append('import re')
        lines.append('from fastjsonschema import JsonSchemaValueException, JsonSchemaValuesException')
        lines.append('')
        lines.append('')
        if self._compile_regexps:
            lines.append('REGEX_PATTERNS = ' + serialize_regexes(self._compile_regexps))
            lines.append('')
        if self._track_dyn_refs:
            lines.append('_DYN_RECURSIVE = ' + repr(set(self._resolver.recursive_anchors)))
            lines.append('_DYN_ANCHORS = ' + repr(self._resolver.dynamic_anchors))
            lines.append('_DYN_VALIDATORS = ' + repr(self._uri_to_validator))
            lines.append('')
        return '\n'.join(lines)


    def _generate_func_code(self):
        if not self._code:
            self.generate_func_code()

    def generate_func_code(self):
        """
        Creates base code of validation function and calls helper
        for creating code by definition.
        """
        self.l('NoneType = type(None)')
        # Generate parts that are referenced and not yet generated
        while self._needed_validation_functions:
            # During generation of validation function, could be needed to generate
            # new one that is added again to `_needed_validation_functions`.
            # Therefore usage of while instead of for loop.
            uri, name = self._needed_validation_functions.popitem()
            self.generate_validation_function(uri, name)

    def generate_validation_function(self, uri, name):
        """
        Generate validation function for given uri with given name
        """
        self._validation_functions_done.add(uri)
        self._uri_to_validator[uri] = name
        self.l('')
        with self._resolver.resolving(uri) as definition:
            signature = 'def {}(data, custom_formats={{}}, name_prefix=None'
            if self._track_annotations:
                signature += ', _ev_keys=None, _ev_idxs=None'
                # Fresh per-function record of which evaluated-set variables
                # have already been initialized in this function. Survives
                # clear_variables (which only resets ``self._variables``).
                self._annotation_vars_seen = set()
                # Reset the scope counter so every function gets a clean
                # ``__saved_keys_N`` numbering.
                self._annotation_scope_counter = 0
            if self._track_dyn_refs:
                signature += ', _dyn_scope=()'
            signature += '):'
            # When the resolved definition has its own ``$id``, descend into
            # that resource scope so dynamic-ref dispatch and $anchor lookups
            # use the canonical URI rather than the path that the caller's
            # ``$ref`` happened to use.
            inner_id = get_id(definition) if isinstance(definition, dict) else ''
            ctx = self._resolver.in_scope(inner_id) if inner_id else contextlib.nullcontext()
            with ctx:
                resource_uri = normalize(self._resolver.resolution_scope) if self._track_dyn_refs else uri
                # Remember this function's resource URI for dyn-ref dispatch.
                self._current_resource_uri = resource_uri
                with self.l(signature, name):
                    if not self._fast_fail:
                        self.l('errors = []')
                    if self._track_annotations:
                        self.l('data__evaluated_keys = set()')
                        self.l('data__evaluated_indices = set()')
                        self._annotation_vars_seen.add('data')
                    if self._track_dyn_refs:
                        # Every entered resource joins the dynamic scope.
                        self.l('_dyn_scope = _dyn_scope + ({!r},)', resource_uri)
                    self.generate_func_code_block(definition, 'data', 'data', clear_variables=True)
                    if not self._fast_fail:
                        self.l('if errors: raise JsonSchemaValuesException(errors)')
                    if self._track_annotations:
                        self.l('if _ev_keys is not None: _ev_keys.update(data__evaluated_keys)')
                        self.l('if _ev_idxs is not None: _ev_idxs.update(data__evaluated_indices)')
                    self.l('return data')

    def ensure_annotation_sets(self):
        """
        Emit ``{variable}__evaluated_keys`` / ``{variable}__evaluated_indices``
        once for the current variable, if annotation tracking is on. Safe to
        call from any keyword handler.
        """
        if not self._track_annotations:
            return
        if self._variable in self._annotation_vars_seen:
            return
        self._annotation_vars_seen.add(self._variable)
        self.l('{variable}__evaluated_keys = set()')
        self.l('{variable}__evaluated_indices = set()')

    def next_scope_id(self):
        """
        Return a monotonic, function-unique id for naming scope-isolation
        save variables in applicator handlers.
        """
        self._annotation_scope_counter += 1
        return self._annotation_scope_counter

    def generate_func_code_block(self, definition, variable, variable_name, clear_variables=False):
        """
        Creates validation rules for current definition.

        Returns the number of validation rules generated as code.
        """
        backup = self._definition, self._variable, self._variable_name
        prev_variable = self._variable
        self._definition, self._variable, self._variable_name = definition, variable, variable_name
        if clear_variables:
            backup_variables = self._variables
            self._variables = set()

        if self._track_annotations and prev_variable is not None and prev_variable != variable:
            # Descending into a different data variable (property / item /
            # additionalProperties / etc.). Re-initialize the sub-scope's
            # evaluated sets so a sibling scope operating on the same data
            # variable (e.g. an ``anyOf`` branch that also descends into the
            # same property) cannot see this scope's annotations.
            self._annotation_vars_seen.add(variable)
            self.l('{variable}__evaluated_keys = set()')
            self.l('{variable}__evaluated_indices = set()')
        else:
            # When tracking annotations, make sure the per-variable evaluated
            # sets exist before any applicator tries to .add() to them.
            self.ensure_annotation_sets()

        # If this subschema declares its own ``$id``, descend into that
        # resource scope so a nested ``$recursiveRef`` / ``$dynamicRef`` (or
        # plain ``$ref``) resolves relative to the right base URI.
        inline_id = (
            get_id(definition) if isinstance(definition, dict) else ''
        )
        if inline_id:
            inline_ctx = self._resolver.in_scope(inline_id)
        else:
            inline_ctx = contextlib.nullcontext()
        with inline_ctx:
            # Inline ``$id``-bearing subschemas also count as an entered
            # resource at runtime, so push the canonical URI onto
            # ``_dyn_scope`` for the duration of this body.
            push_dyn = bool(inline_id) and self._track_dyn_refs
            if push_dyn:
                resource_uri = normalize(self._resolver.resolution_scope)
                dyn_save = 'dyn_save_{}'.format(self.next_scope_id())
                self.l('{} = _dyn_scope', dyn_save)
                self.l('_dyn_scope = _dyn_scope + ({!r},)', resource_uri)
            count = self._generate_func_code_block(definition)
            if push_dyn:
                self.l('_dyn_scope = {}', dyn_save)

        self._definition, self._variable, self._variable_name = backup
        if clear_variables:
            self._variables = backup_variables

        return count

    def _generate_func_code_block(self, definition):
        if not isinstance(definition, dict):
            raise JsonSchemaDefinitionException("definition must be an object")
        if '$ref' in definition:
            if self._ref_overrides_siblings:
                # Pre-2019-09: $ref suppresses sibling keywords.
                return self.generate_ref()
            # 2019-09+: $ref is validated alongside siblings.
            self.generate_ref()
            return 1 + self.run_generate_functions(definition)
        return self.run_generate_functions(definition)

    def run_generate_functions(self, definition):
        """Returns the number of generate functions that were executed."""
        count = 0
        for key, func in self._json_keywords_to_function.items():
            if key in definition:
                func()
                count += 1
        return count

    def generate_ref(self):
        """
        Ref can be link to remote or local definition.

        .. code-block:: python

            {'$ref': 'http://json-schema.org/draft-04/schema#'}
            {
                'properties': {
                    'foo': {'type': 'integer'},
                    'bar': {'$ref': '#/properties/foo'}
                }
            }
        """
        with self._resolver.in_scope(self._definition['$ref']):
            name = self._resolver.get_scope_name()
            uri = self._resolver.get_uri()
            if uri not in self._validation_functions_done:
                self._needed_validation_functions[uri] = name
            # call validation function
            assert self._variable_name.startswith("data")
            path = self._variable_name[4:]
            name_arg = '(name_prefix or "data") + "{}"'.format(path)
            if '{' in name_arg:
                name_arg = name_arg + '.format(**locals())'
            extras = ''
            if self._track_annotations:
                extras += (
                    ', _ev_keys={variable}__evaluated_keys'
                    ', _ev_idxs={variable}__evaluated_indices'
                )
            if self._track_dyn_refs:
                extras += ', _dyn_scope=_dyn_scope'
            self.l(
                '{}({variable}, custom_formats, {name_arg}' + extras + ')',
                name, name_arg=name_arg,
            )


    # pylint: disable=invalid-name
    @indent
    def l(self, line, *args, **kwds):
        """
        Short-cut of line. Used for inserting line. It's formated with parameters
        ``variable``, ``variable_name`` (as ``name`` for short-cut), all keys from
        current JSON schema ``definition`` and also passed arguments in ``args``
        and named ``kwds``.

        .. code-block:: python

            self.l('if {variable} not in {enum}: raise JsonSchemaValueException("Wrong!")')

        When you want to indent block, use it as context manager. For example:

        .. code-block:: python

            with self.l('if {variable} not in {enum}:'):
                self.l('raise JsonSchemaValueException("Wrong!")')
        """
        spaces = ' ' * self.INDENT * self._indent

        name = self._variable_name
        if name:
            # Add name_prefix to the name when it is being outputted.
            assert name.startswith('data')
            name = '" + (name_prefix or "data") + "' + name[4:]
            if '{' in name:
                name = name + '".format(**locals()) + "'

        context = dict(
            self._definition if self._definition and self._definition is not True else {},
            variable=self._variable,
            name=name,
            **kwds
        )
        line = line.format(*args, **context)
        line = line.replace('\n', '\\n').replace('\r', '\\r')
        self._code.append(spaces + line)
        return line

    def e(self, string):
        """
        Short-cut of escape. Used for inserting user values into a string message.

        .. code-block:: python

            self.l('raise JsonSchemaValueException("Variable: {}")', self.e(variable))
        """
        if isinstance(string, str):
            return string.encode('unicode_escape').decode('ascii').replace('"', '\\"')
        return str(string).replace('"', '\\"')

    def exc(self, msg, *args, append_to_msg=None, rule=None):
        """
        Short-cut for creating raising exception in the code.
        """
        if not self._detailed_exceptions:
            if self._fast_fail:
                self.l('raise JsonSchemaValueException("'+msg+'")', *args)
            else:
                self.l('errors.append(JsonSchemaValueException("'+msg+'"))', *args)
            return

        arg = '"'+msg+'"'
        if append_to_msg:
            arg += ' + (' + append_to_msg + ')'
        # pylint: disable=line-too-long
        msg = (
            'raise JsonSchemaValueException('+arg+', value={variable}, name="{name}", definition={definition}, rule={rule})'
            if self._fast_fail else
            'errors.append(JsonSchemaValueException('+arg+', value={variable}, name="{name}", definition={definition}, rule={rule}))'
        )
        definition = self._expand_refs(self._definition)
        definition_rule = self.e(definition.get(rule) if isinstance(definition, dict) else None)
        self.l(msg, *args, definition=repr(definition), rule=repr(rule), definition_rule=definition_rule)

    def _expand_refs(self, definition):
        if isinstance(definition, list):
            return [self._expand_refs(v) for v in definition]
        if not isinstance(definition, dict):
            return definition
        if "$ref" in definition and isinstance(definition["$ref"], str):
            with self._resolver.resolving(definition["$ref"]) as schema:
                return schema
        return {k: self._expand_refs(v) for k, v in definition.items()}

    def create_variable_with_length(self):
        """
        Append code for creating variable with length of that variable
        (for example length of list or dictionary) with name ``{variable}_len``.
        It can be called several times and always it's done only when that variable
        still does not exists.
        """
        variable_name = '{}_len'.format(self._variable)
        if variable_name in self._variables:
            return
        self._variables.add(variable_name)
        self.l('{variable}_len = len({variable})')

    def create_variable_keys(self):
        """
        Append code for creating variable with keys of that variable (dictionary)
        with a name ``{variable}_keys``. Similar to `create_variable_with_length`.
        """
        variable_name = '{}_keys'.format(self._variable)
        if variable_name in self._variables:
            return
        self._variables.add(variable_name)
        self.l('{variable}_keys = set({variable}.keys())')

    def create_variable_is_list(self):
        """
        Append code for creating variable with bool if it's instance of list
        with a name ``{variable}_is_list``. Similar to `create_variable_with_length`.
        """
        variable_name = '{}_is_list'.format(self._variable)
        if variable_name in self._variables:
            return
        self._variables.add(variable_name)
        self.l('{variable}_is_list = isinstance({variable}, (list, tuple))')

    def create_variable_is_dict(self):
        """
        Append code for creating variable with bool if it's instance of list
        with a name ``{variable}_is_dict``. Similar to `create_variable_with_length`.
        """
        variable_name = '{}_is_dict'.format(self._variable)
        if variable_name in self._variables:
            return
        self._variables.add(variable_name)
        self.l('{variable}_is_dict = isinstance({variable}, dict)')


def serialize_regexes(patterns_dict):
    # Unfortunately using `pprint.pformat` is causing errors
    # specially with big regexes
    regex_patterns = (
        repr(k) + ": " + repr_regex(v)
        for k, v in patterns_dict.items()
    )
    return '{\n    ' + ",\n    ".join(regex_patterns) + "\n}"


def repr_regex(regex):
    all_flags = ("A", "I", "DEBUG", "L", "M", "S", "X")
    flags = " | ".join(f"re.{f}" for f in all_flags if regex.flags & getattr(re, f))
    flags = ", " + flags if flags else ""
    return "re.compile({!r}{})".format(regex.pattern, flags)

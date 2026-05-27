from .draft06 import CodeGeneratorDraft06


class CodeGeneratorDraft07(CodeGeneratorDraft06):
    FORMAT_REGEXS = dict(CodeGeneratorDraft06.FORMAT_REGEXS, **{
        'date': r'^(?P<year>\d{4})-(?P<month>(0[1-9]|1[0-2]))-(?P<day>(0[1-9]|[12]\d|3[01]))\Z',
        'iri': r'^\w+:(\/?\/?)[^\s]+\Z',
        'iri-reference': r'^(\w+:(\/?\/?))?[^#\\\s]*(#[^\\\s]*)?\Z',
        'idn-email': r'^[^@]+@[^@]+\.[^@]+\Z',
        # pylint: disable=line-too-long
        'idn-hostname': r'^(?!-)(xn--)?[a-zA-Z0-9][a-zA-Z0-9-_]{0,61}[a-zA-Z0-9]{0,1}\.(?!-)(xn--)?([a-zA-Z0-9\-]{1,50}|[a-zA-Z0-9-]{1,30}\.[a-zA-Z]{2,})$',
        'relative-json-pointer': r'^(?:0|[1-9][0-9]*)(?:#|(?:\/(?:[^~/]|~0|~1)*)*)\Z',
        #'regex': r'',
        'time': (
            r'^(?P<hour>\d{1,2}):(?P<minute>\d{1,2})'
            r'(?::(?P<second>\d{1,2})(?:\.(?P<microsecond>\d{1,6}))?'
            r'([zZ]|[+-]\d\d:\d\d)?)?\Z'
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
        fast_fail=True
    ):
        super().__init__(definition, resolver, formats, use_default, use_formats, detailed_exceptions, fast_fail)
        # pylint: disable=duplicate-code
        self._json_keywords_to_function.update((
            ('if', self.generate_if_then_else),
            ('contentEncoding', self.generate_content_encoding),
            ('contentMediaType', self.generate_content_media_type),
        ))

    def generate_if_then_else(self):
        """
        Implementation of if-then-else.

        .. code-block:: python

            {
                'if': {
                    'exclusiveMaximum': 0,
                },
                'then': {
                    'minimum': -10,
                },
                'else': {
                    'multipleOf': 2,
                },
            }

        Valid values are any between -10 and 0 or any multiplication of two.
        """
        if self._track_annotations:
            # Spec: when ``if`` matches, ``if``'s + ``then``'s annotations
            # are kept; when ``if`` fails, only ``else``'s annotations are
            # kept. Run each branch in an isolated scope and merge into the
            # outer set only along the success path.
            scope = self.next_scope_id()
            self.l('{variable}__saved_keys{n} = {variable}__evaluated_keys', n=scope)
            self.l('{variable}__saved_idxs{n} = {variable}__evaluated_indices', n=scope)
            self.l('{variable}__evaluated_keys = set()')
            self.l('{variable}__evaluated_indices = set()')
            with self.l('try:', optimize=False):
                code_len = len(self._code)
                self.generate_func_code_block(
                    self._definition['if'], self._variable, self._variable_name, clear_variables=True,
                )
                if len(self._code) == code_len:
                    self.l('pass')
            with self.l('except JsonSchemaValueException:'):
                # ``if`` failed: drop its evaluations.
                self.l('{variable}__evaluated_keys = set()')
                self.l('{variable}__evaluated_indices = set()')
                if 'else' in self._definition:
                    self.generate_func_code_block(
                        self._definition['else'], self._variable, self._variable_name, clear_variables=True,
                    )
            if 'then' in self._definition:
                with self.l('else:'):
                    self.generate_func_code_block(
                        self._definition['then'], self._variable, self._variable_name, clear_variables=True,
                    )
            # Merge the surviving branch's evaluations back into outer.
            # If the construct failed mid-way, an exception is propagating
            # and any caller catching it is responsible for restoring state.
            self.l('{variable}__evaluated_keys = {variable}__saved_keys{n} | {variable}__evaluated_keys', n=scope)
            self.l('{variable}__evaluated_indices = {variable}__saved_idxs{n} | {variable}__evaluated_indices', n=scope)
            return

        with self.l('try:', optimize=False):
            code_len = len(self._code)
            self.generate_func_code_block(
                self._definition['if'],
                self._variable,
                self._variable_name,
                clear_variables=True
            )
            if len(self._code) == code_len:
                self.l('pass')
        with self.l('except JsonSchemaValueException:'):
            if 'else' in self._definition:
                self.generate_func_code_block(
                    self._definition['else'],
                    self._variable,
                    self._variable_name,
                    clear_variables=True
                )
            else:
                self.l('pass')
        if 'then' in self._definition:
            with self.l('else:'):
                self.generate_func_code_block(
                    self._definition['then'],
                    self._variable,
                    self._variable_name,
                    clear_variables=True
                )

    def generate_content_encoding(self):
        """
        Means decoding value when it's encoded by base64.

        .. code-block:: python

            {
                'contentEncoding': 'base64',
            }
        """
        if self._definition['contentEncoding'] == 'base64':
            with self.l('if isinstance({variable}, str):'):
                with self.l('try:'):
                    self.l('import base64')
                    self.l('{variable} = base64.b64decode({variable})')
                with self.l('except Exception:'):
                    self.exc('{name} must be encoded by base64')
                with self.l('if {variable} == "":'):
                    self.exc('contentEncoding must be base64')

    def generate_content_media_type(self):
        """
        Means loading value when it's specified as JSON.

        .. code-block:: python

            {
                'contentMediaType': 'application/json',
            }
        """
        if self._definition['contentMediaType'] == 'application/json':
            with self.l('if isinstance({variable}, bytes):'):
                with self.l('try:'):
                    self.l('{variable} = {variable}.decode("utf-8")')
                with self.l('except Exception:'):
                    self.exc('{name} must encoded by utf8')
            with self.l('if isinstance({variable}, str):'):
                with self.l('try:'):
                    self.l('import json')
                    self.l('{variable} = json.loads({variable})')
                with self.l('except Exception:'):
                    self.exc('{name} must be valid JSON')

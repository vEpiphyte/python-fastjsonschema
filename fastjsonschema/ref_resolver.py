# pylint: disable=import-outside-toplevel

"""
JSON Schema URI resolution scopes and dereferencing

https://tools.ietf.org/id/draft-zyp-json-schema-04.html#rfc.section.7

Code adapted from https://github.com/Julian/jsonschema
"""

import contextlib
import json
import re
import sys
from urllib import parse as urlparse
from urllib.parse import unquote

from .exceptions import JsonSchemaDefinitionException

MAX_SCHEMA_WALK_DEPTH = min(500, sys.getrecursionlimit() // 2)

# Keywords whose value is an array of schemas; walk() recurses into them.
_SCHEMA_ARRAY_KEYWORDS = frozenset((
    'allOf', 'anyOf', 'oneOf', 'items', 'prefixItems',
))
# Keywords whose value is JSON data, not a schema. Skip to avoid accidentally
# registering anchors / ids that occur in data examples.
_DATA_KEYWORDS = frozenset((
    'enum', 'const', 'default', 'examples',
))


def get_id(schema):
    """
    Originally ID was `id` and since v7 it's `$id`.
    """
    return schema.get('$id', schema.get('id', ''))


def resolve_path(schema, fragment):
    """
    Return definition from path.

    Path is unescaped according https://tools.ietf.org/html/rfc6901
    """
    fragment = fragment.lstrip('/')
    parts = unquote(fragment).split('/') if fragment else []
    for part in parts:
        part = part.replace('~1', '/').replace('~0', '~')
        if isinstance(schema, list):
            schema = schema[int(part)]
        elif part in schema:
            schema = schema[part]
        else:
            raise JsonSchemaDefinitionException('Unresolvable ref: {}'.format(part))
    return schema


def normalize(uri):
    return urlparse.urlsplit(uri).geturl()


def resolve_remote(uri, handlers):
    """
    Resolve a remote ``uri``.

    .. note::

        urllib library is used to fetch requests from the remote ``uri``
        if handlers does notdefine otherwise.
    """
    scheme = urlparse.urlsplit(uri).scheme
    if scheme in handlers:
        result = handlers[scheme](uri)
    else:
        from urllib.request import urlopen

        with urlopen(uri) as response:
            encoding = response.info().get_content_charset() or 'utf-8'
            try:
                result = json.loads(response.read().decode(encoding),)
            except ValueError as exc:
                raise JsonSchemaDefinitionException('{} failed to decode'.format(uri)) from exc
    return result


class RefResolver:
    """
    Resolve JSON References.
    """

    # pylint: disable=dangerous-default-value,too-many-arguments
    def __init__(self, base_uri, schema, store={}, cache=True, handlers={}):
        """
        `base_uri` is URI of the referring document from the `schema`.
        `store` is an dictionary that will be used to cache the fetched schemas
        (if `cache=True`).

        Please notice that you can have caching problems when compiling schemas
        with colliding `$ref`. To force overwriting use `cache=False` or
        explicitly pass the `store` argument (with a brand new dictionary)
        """
        self.base_uri = base_uri
        self.resolution_scope = base_uri
        self.schema = schema
        self.store = store
        self.cache = cache
        self.handlers = handlers
        self._walked_uris = set()
        # Resources whose root declares ``$recursiveAnchor: true``. Keys are
        # normalized resource URIs. Populated during ``walk()``.
        self.recursive_anchors = set()
        # ``$dynamicAnchor`` registry: resource URI -> {anchor_name: schema_uri}.
        self.dynamic_anchors = {}
        self.walk(schema)
        self._walked_uris.add(normalize(base_uri) if base_uri else '')

    @classmethod
    def from_schema(cls, schema, handlers={}, **kwargs):
        """
        Construct a resolver from a JSON schema object.
        """
        return cls(
            get_id(schema) if isinstance(schema, dict) else '',
            schema,
            handlers=handlers,
            **kwargs
        )

    @contextlib.contextmanager
    def in_scope(self, scope: str):
        """
        Context manager to handle current scope.
        """
        old_scope = self.resolution_scope
        self.resolution_scope = urlparse.urljoin(old_scope, scope)
        try:
            yield
        finally:
            self.resolution_scope = old_scope

    @contextlib.contextmanager
    def resolving(self, ref: str):
        """
        Context manager which resolves a JSON ``ref`` and enters the
        resolution scope of this ref.
        """
        new_uri = urlparse.urljoin(self.resolution_scope, ref)
        uri, fragment = urlparse.urldefrag(new_uri)

        document_uri = uri or self.base_uri

        if uri and normalize(uri) in self.store:
            schema = self.store[normalize(uri)]
        elif not uri or uri == self.base_uri:
            schema = self.schema
        else:
            schema = resolve_remote(uri, self.handlers)
            if self.cache:
                self.store[normalize(uri)] = schema

        old_base_uri, old_schema = self.base_uri, self.schema
        self.base_uri, self.schema = document_uri, schema
        try:
            with self.in_scope(document_uri):
                self._ensure_walked(document_uri, schema)
                if fragment and not fragment.startswith('/'):
                    plain_name = normalize(urlparse.urljoin(document_uri, '#' + fragment))
                    if plain_name in self.store:
                        yield self.store[plain_name]
                        return
                    raise JsonSchemaDefinitionException('Unresolvable ref: {}'.format(fragment))
                yield resolve_path(schema, fragment)
        finally:
            self.base_uri, self.schema = old_base_uri, old_schema

    def _ensure_walked(self, uri, schema):
        normalized = normalize(uri) if uri else ''
        if normalized in self._walked_uris:
            return
        self.walk(schema)
        self._walked_uris.add(normalized)

    def get_uri(self):
        return normalize(self.resolution_scope)

    def get_scope_name(self):
        """
        Get current scope and return it as a valid function name.
        """
        name = 'validate_' + unquote(self.resolution_scope).replace('~1', '_').replace('~0', '_').replace('"', '')
        name = re.sub(r'($[^a-zA-Z]|[^a-zA-Z0-9])', '_', name)
        name = name.lower().rstrip('_')
        return name

    def walk(self, node: dict, depth=0):
        """
        Walk thru schema and dereferencing ``id`` and ``$ref`` instances
        """
        if depth >= MAX_SCHEMA_WALK_DEPTH:
            raise JsonSchemaDefinitionException(
                'Schema is too deeply nested (maximum depth is {})'.format(MAX_SCHEMA_WALK_DEPTH)
            )

        if isinstance(node, bool):
            return

        # Rewrite a sibling ``$ref`` to absolute form (pre-draft-2019 schemas
        # have no other siblings worth walking, but 2019-09+ does, so we still
        # fall through to the scope/recurse handling below).
        if '$ref' in node and isinstance(node['$ref'], str):
            node['$ref'] = urlparse.urljoin(self.resolution_scope, node['$ref'])

        if ('$id' in node or 'id' in node) and isinstance(get_id(node), str):
            with self.in_scope(get_id(node)):
                self.store[normalize(self.resolution_scope)] = node
                self._register_anchor(node)
                self._register_dynamic(node)
                for key, item in node.items():
                    if key in _DATA_KEYWORDS:
                        continue
                    if isinstance(item, dict):
                        self.walk(item, depth + 1)
                    elif isinstance(item, list) and key in _SCHEMA_ARRAY_KEYWORDS:
                        for child in item:
                            if isinstance(child, dict):
                                self.walk(child, depth + 1)
        else:
            self._register_anchor(node)
            self._register_dynamic(node)
            for key, item in node.items():
                if key in _DATA_KEYWORDS:
                    continue
                if isinstance(item, dict):
                    self.walk(item, depth + 1)
                elif isinstance(item, list) and key in _SCHEMA_ARRAY_KEYWORDS:
                    for child in item:
                        if isinstance(child, dict):
                            self.walk(child, depth + 1)

    def _register_anchor(self, node):
        """
        Register a draft 2019-09+ ``$anchor`` against the current resolution
        scope so plain-name ``$ref``s can find it.
        """
        anchor = node.get('$anchor')
        if isinstance(anchor, str) and anchor:
            anchor_uri = normalize(urlparse.urljoin(self.resolution_scope, '#' + anchor))
            self.store.setdefault(anchor_uri, node)

    def _register_dynamic(self, node):
        """
        Register draft 2019-09 ``$recursiveAnchor`` and 2020-12
        ``$dynamicAnchor`` so dynamic-ref dispatch can find them at runtime.
        """
        resource = normalize(self.resolution_scope)
        if node.get('$recursiveAnchor') is True:
            self.recursive_anchors.add(resource)
        dyn = node.get('$dynamicAnchor')
        if isinstance(dyn, str) and dyn:
            anchor_uri = normalize(urlparse.urljoin(self.resolution_scope, '#' + dyn))
            # Also store the anchor as a plain-name fragment so static $ref
            # to that anchor resolves; the dynamic lookup uses the name alone.
            self.store.setdefault(anchor_uri, node)
            self.dynamic_anchors.setdefault(resource, {})[dyn] = anchor_uri

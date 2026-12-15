# SPDX-FileCopyrightText: 2016-2025 CERN.
# SPDX-FileCopyrightText: 2024 Graz University of Technology.
# SPDX-License-Identifier: MIT

"""File serving helpers for Files REST API."""

import hashlib
import mimetypes
import os
import unicodedata
import warnings
from time import time
from urllib.parse import quote, urlsplit

from flask import current_app, make_response, request
from invenio_db import db
from werkzeug.datastructures import Headers

MIMETYPE_TEXTFILES = {"readme"}

MIMETYPE_WHITELIST = {
    "audio/aac",
    "audio/flac",
    "audio/mp4",
    "audio/mpeg",
    "audio/ogg",
    "audio/wav",
    "audio/webm",
    "audio/x-flac",
    "audio/x-wav",
    "image/avif",
    "image/bmp",
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/tiff",
    "image/webp",
    "text/plain",
    "video/mp4",
    "video/ogg",
    "video/quicktime",
    "video/webm",
}
"""List of whitelisted MIME types.

.. warning::

   Do not add new types to this list unless you know what you are doing. You
   could potentially open up for XSS attacks. For examples of types that
   execute JavaScript even with ``nosniff``, see
   https://github.com/BlackFan/content-type-research/blob/master/XSS.md
   (a community list, not an exhaustive one).
"""

MIMETYPE_PLAINTEXT = {
    "application/javascript",
    "application/json",
    "application/x-sh",
    "application/x-tex",
    "application/xhtml+xml",
    "application/xml",
    "application/yaml",
    "text/css",
    "text/csv",
    "text/html",
    "image/svg+xml",
}
"""MIME types served as ``text/plain``.

Any other ``text/*`` type, and any ``+json`` or ``+xml`` suffix type, is served
as ``text/plain`` too. This covers known script-executing types, e.g. those
in https://github.com/BlackFan/content-type-research/blob/master/XSS.md.
"""


def chunk_size_or_default(chunk_size):
    """Use default chunksize if not configured."""
    return chunk_size or 5 * 1024 * 1024  # 5MiB


def send_stream(
    stream,
    filename,
    size,
    mtime,
    mimetype=None,
    restricted=True,
    as_attachment=False,
    etag=None,
    content_md5=None,
    chunk_size=None,
    conditional=True,
    trusted=False,
):
    """Send the contents of a file to the client.

    .. warning::

        It is very easy to be exposed to Cross-Site Scripting (XSS) attacks if
        you serve user uploaded files. Here are some recommendations:

            1. Serve user uploaded files from a separate domain
               (not a subdomain). This way a malicious file can only attack
               other user uploaded files.
            2. Prevent the browser from rendering and executing HTML files (by
               setting ``trusted=False``).
            3. Force the browser to download the file as an attachment
               (``as_attachment=True``).

    :param stream: The file stream to send.
    :param filename: The file name.
    :param size: The file size.
    :param mtime: A Unix timestamp that represents last modified time (UTC).
    :param mimetype: The file mimetype. If ``None``, the module will try to
        guess. (Default: ``None``)
    :param restricted: If the file is not restricted, the module will set the
        cache-control. (Default: ``True``)
    :param as_attachment: If the file is an attachment. (Default: ``False``)
    :param etag: If defined, it will be set as HTTP E-Tag.
    :param content_md5: If defined, a HTTP Content-MD5 header will be set.
    :param chunk_size: The chunk size.
    :param conditional: Make the response conditional to the request.
        (Default: ``True``)
    :param trusted: Do not enable this option unless you know what you are
        doing. By default this function will send HTTP headers and MIME types
        that prevents your browser from rendering e.g. a HTML file which could
        contain a malicious script tag.
        (Default: ``False``)
    :returns: A Flask response instance.
    """
    chunk_size = chunk_size_or_default(chunk_size)

    # Guess mimetype from filename if not provided.
    if mimetype is None and filename:
        mimetype = mimetypes.guess_type(filename)[0]
    if mimetype is None:
        mimetype = "application/octet-stream"

    # Construct headers
    headers = Headers()

    # Set Content-Length for the full response
    headers["Content-Length"] = size

    if content_md5:
        headers["Content-MD5"] = content_md5

    if not trusted:
        # Sanitize MIME type
        mimetype = sanitize_mimetype(mimetype, filename=filename)
        # See https://www.owasp.org/index.php/OWASP_Secure_Headers_Project
        # Prevent JavaScript execution
        headers["Content-Security-Policy"] = "default-src 'none';"
        # Prevent MIME type sniffing for browser.
        headers["X-Content-Type-Options"] = "nosniff"
        # Prevent opening of downloaded file by IE
        headers["X-Download-Options"] = "noopen"
        # Prevent cross domain requests from Flash/Acrobat.
        headers["X-Permitted-Cross-Domain-Policies"] = "none"
        # Prevent files from being embedded in frame, iframe and object tags.
        headers["X-Frame-Options"] = "deny"
        # Enable XSS protection (IE, Chrome, Safari)
        headers["X-XSS-Protection"] = "1; mode=block"

    # Force Content-Disposition for application/octet-stream to prevent
    # Content-Type sniffing.
    if as_attachment or mimetype == "application/octet-stream":
        disposition = "attachment"
    else:
        disposition = "inline"

    filenames = content_disposition_filenames(filename) if filename else {}
    headers.add("Content-Disposition", disposition, **filenames)

    # Construct response object.
    rv = current_app.response_class(
        stream,
        mimetype=mimetype,
        headers=headers,
        direct_passthrough=True,
    )

    # Set etag if defined
    if etag:
        rv.set_etag(etag)

    # Set last modified time
    if mtime is not None:
        rv.last_modified = int(mtime)

    # Set cache-control
    if not restricted:
        rv.cache_control.public = True
        # See flask config variable "SEND_FILE_MAX_AGE_DEFAULT"
        # https://flask.palletsprojects.com/en/2.1.x/api/#flask.Flask.get_send_file_max_age
        cache_timeout = current_app.get_send_file_max_age(filename)
        if cache_timeout is not None:
            rv.cache_control.max_age = cache_timeout
            rv.expires = int(time() + cache_timeout)
    else:
        rv.cache_control.no_cache = True

    if conditional:
        accept_ranges = current_app.config.get("FILES_REST_ALLOW_RANGE_REQUESTS", False)
        rv = rv.make_conditional(
            request,
            accept_ranges=accept_ranges,
            complete_length=size,
        )
        if accept_ranges and "Accept-Ranges" not in rv.headers:
            # werkzeug does not set Accept-Ranges header unless byte range is requested
            # we want to advertise that we support byte ranges, so we set it here explicitly
            rv.headers["Accept-Ranges"] = "bytes"

    return rv


def content_disposition_filenames(filename):
    """Content-Disposition filename parameters, RFC 5987 encoded for non-ASCII names."""
    # Control characters are invalid in a header value, e.g. "\n" makes werkzeug
    # raise and "\x1a" makes proxies and file servers answer with a 400.
    filename = "".join(c for c in filename if unicodedata.category(c) != "Cc")
    if not filename:
        return {}
    # see https://github.com/pallets/werkzeug/blob/3.1.9/src/werkzeug/utils.py#L448-L461
    try:
        filename.encode("ascii")
    except UnicodeEncodeError:
        simple = unicodedata.normalize("NFKD", filename)
        simple = simple.encode("ascii", "ignore").decode("ascii")
        # safe = RFC 5987 attr-char
        quoted = quote(filename, safe="!#$&+-.^_`|~")
        return {"filename": simple, "filename*": f"UTF-8''{quoted}"}
    return {"filename": filename}


def sanitize_mimetype(mimetype, filename=None):
    """Sanitize a MIME type so the browser does not render the file."""
    # Normalize to the bare lowercase type, e.g. "Image/PNG; foo=bar" -> "image/png"
    mimetype = (mimetype or "").split(";", 1)[0].strip().lower()
    # Allow some few mime type like plain text, images, audio and video.
    if mimetype in MIMETYPE_WHITELIST:
        return mimetype
    # Rewrite HTML, JavaScript, CSS, SVG, source code etc to text/plain.
    if (
        mimetype in MIMETYPE_PLAINTEXT
        or mimetype.startswith("text/")
        or mimetype.endswith(("+json", "+xml"))
        or (filename and filename.lower() in MIMETYPE_TEXTFILES)
    ):
        return "text/plain"
    # Default
    return "application/octet-stream"


def make_path(base_uri, path, filename, path_dimensions, split_length):
    """Generate a path as base location for file instance.

    :param base_uri: The base URI.
    :param path: The relative path.
    :param path_dimensions: Number of chunks the path should be split into.
    :param split_length: The length of any chunk.
    :returns: A string representing the full path.
    """
    assert len(path) > path_dimensions * split_length

    uri_parts = []
    for i in range(path_dimensions):
        uri_parts.append(path[0:split_length])
        path = path[split_length:]
    uri_parts.append(path)
    uri_parts.append(filename)

    return os.path.join(base_uri, *uri_parts)


def compute_md5_checksum(stream, **kwargs):
    """Get helper method to compute MD5 checksum from a stream.

    :param stream: The input stream.
    :returns: The MD5 checksum.
    """
    return compute_checksum(stream, "md5", hashlib.md5(), **kwargs)


def compute_checksum(
    stream, algo, message_digest, chunk_size=None, progress_callback=None
):
    """Get helper method to compute checksum from a stream.

    :param stream: File-like object.
    :param algo: Identifier for checksum algorithm.
    :param messsage_digest: A message digest instance.
    :param chunk_size: Read at most size bytes from the file at a time.
    :param progress_callback: Function accepting one argument with number
        of bytes read. (Default: ``None``)
    :returns: The checksum.
    """
    chunk_size = chunk_size_or_default(chunk_size)

    bytes_read = 0
    while 1:
        chunk = stream.read(chunk_size)
        if not chunk:
            if progress_callback:
                progress_callback(bytes_read)
            break
        message_digest.update(chunk)
        bytes_read += len(chunk)
        if progress_callback:
            progress_callback(bytes_read)
    return "{0}:{1}".format(algo, message_digest.hexdigest())


def populate_from_path(bucket, source, checksum=True, key_prefix="", chunk_size=None):
    """Populate a ``bucket`` from all files in path.

    :param bucket: The bucket (instance or id) to create the object in.
    :param source: The file or directory path.
    :param checksum: If ``True`` then a MD5 checksum will be computed for each
        file. (Default: ``True``)
    :param key_prefix: The key prefix for the bucket.
    :param chunk_size: Chunk size to read from file.
    :returns: A iterator for all
        :class:`invenio_files_rest.models.ObjectVersion` instances.
    """
    from .models import FileInstance, ObjectVersion

    def create_file(key, path):
        """Create new ``ObjectVersion`` from path or existing ``FileInstance``.

        It checks MD5 checksum and size of existing ``FileInstance``s.
        """
        key = key_prefix + key

        if checksum:
            file_checksum = compute_md5_checksum(
                open(path, "rb"), chunk_size=chunk_size
            )
            file_instance = (
                db.session.query(FileInstance)
                .filter_by(checksum=file_checksum, size=os.path.getsize(path))
                .first()
            )
            if file_instance:
                return ObjectVersion.create(bucket, key, _file_id=file_instance.id)
        return ObjectVersion.create(bucket, key, stream=open(path, "rb"))

    if os.path.isfile(source):
        yield create_file(os.path.basename(source), source)
    else:
        for root, dirs, files in os.walk(source, topdown=False):
            for name in files:
                filename = os.path.join(root, name)
                assert filename.startswith(source)
                parts = [p for p in filename[len(source) :].split(os.sep) if p]
                yield create_file("/".join(parts), os.path.join(root, name))


def create_file_streaming_redirect_response(obj):
    """Redirect response generating function."""
    warnings.warn("This streaming does not support multiple storage backends.")
    response = make_response()
    redirect_url_base = "/user_files/"
    redirect_url_key = urlsplit(obj.file.uri).path
    response.headers["X-Accel-Redirect"] = redirect_url_base + redirect_url_key[1:]
    return response

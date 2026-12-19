"""Logging setup for VIP: diagnostics always go to stderr.

stdout is reserved for CLI JSON output and MCP JSON-RPC frames.
"""
import logging
import sys

LOGGER_NAME = 'vip'
_HANDLER_MARK = '_vip_stderr_handler'


def configure_logging(level='INFO'):
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            logger.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    setattr(handler, _HANDLER_MARK, True)
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s'))
    logger.addHandler(handler)
    logger.propagate = False
    return logger


def get_logger(name=None):
    return logging.getLogger(LOGGER_NAME if not name else LOGGER_NAME + '.' + name)

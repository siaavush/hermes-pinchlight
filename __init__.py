"""Eyeline: talk to Hermes through Meta Ray-Ban Display glasses. Unofficial."""

from hermes_sdk import Plugin

from .eyeline.plugin import declare

plugin = Plugin()
declare(plugin)

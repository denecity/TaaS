# plugins/

Put your own plugins here, one folder each with a `plugin.toml` and an `__init__.py` that defines `register(ctx)`. TaaS loads them on startup and re-activates them when the content snapshot changes. **Settings → Plugins** shows which are active and why.

How to write one: [docs/PLUGIN_GUIDE.md](../docs/PLUGIN_GUIDE.md). A complete example to copy: [docs/examples/plugins/crushers](../docs/examples/plugins/crushers/).

Other plugin folders can be added in `taas.toml` (`plugins.paths`).

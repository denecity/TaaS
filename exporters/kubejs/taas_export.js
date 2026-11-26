// TaaS runtime export v1 (IMPLEMENTATION_PLAN 5.4). EXPERIMENTAL until verified in game (IN_GAME_CHECKLIST C1).
//
// Install: copy this file to <game_dir>/kubejs/server_scripts/taas_export.js. It runs when a world (singleplayer
// or dedicated server) has loaded, and again on `/taas_export`. Output: <game_dir>/taas-export/
//   manifest.json   {format: "taas-export", version: 1, minecraft, loader, loader_version, exported_at, mods}
//   items.json      {values: [{id, max_stack, tags}]}
//   blocks.json     {values: [{id, item, states, default_state, tags}]}
//   tags.json       {registry: {tag: [ids]}}
//   recipes.json    {values: [{id, type, json}]}  (the recipe as the game holds it after data packs and scripts)
// KubeJS can only write whole JSON documents, so lists are JSON arrays under "values"; the importer accepts
// both these and .jsonl files. Written for KubeJS 2101 (Minecraft 1.21.1, NeoForge).

const $BuiltInRegistries = Java.loadClass('net.minecraft.core.registries.BuiltInRegistries')
const $Recipe = Java.loadClass('net.minecraft.world.item.crafting.Recipe')
const $JsonOps = Java.loadClass('com.mojang.serialization.JsonOps')
const $JsonObject = Java.loadClass('com.google.gson.JsonObject')
const $JsonArray = Java.loadClass('com.google.gson.JsonArray')
const $ModList = Java.loadClass('net.neoforged.fml.ModList')
const $SharedConstants = Java.loadClass('net.minecraft.SharedConstants')

const TAAS_DIR = 'taas-export'

function taasArray(values) {
  const arr = new $JsonArray()
  values.forEach(v => arr.add(v))
  const obj = new $JsonObject()
  obj.add('values', arr)
  return obj
}

function taasStrings(list) {
  const arr = new $JsonArray()
  list.forEach(s => arr.add(String(s)))
  return arr
}

function taasTagsOf(registry) {
  // registry tag id -> member ids
  const out = {}
  registry.getTags().forEach(pair => {
    const tag = String(pair.getFirst().location())
    const members = []
    pair.getSecond().forEach(holder => {
      holder.unwrapKey().ifPresent(key => members.push(String(key.location())))
    })
    out[tag] = members
  })
  return out
}

function taasInvert(tags) {
  const out = {}
  Object.keys(tags).forEach(tag => {
    tags[tag].forEach(id => {
      if (!out[id]) out[id] = []
      out[id].push(tag)
    })
  })
  return out
}

function taasExport(server) {
  const started = Date.now()
  const ops = server.registryAccess().createSerializationContext($JsonOps.INSTANCE)

  // tags
  const itemTags = taasTagsOf($BuiltInRegistries.ITEM)
  const blockTags = taasTagsOf($BuiltInRegistries.BLOCK)
  const fluidTags = taasTagsOf($BuiltInRegistries.FLUID)
  const tagsJson = new $JsonObject()
  const registries = { item: itemTags, block: blockTags, fluid: fluidTags }
  Object.keys(registries).forEach(reg => {
    const r = new $JsonObject()
    Object.keys(registries[reg]).forEach(tag => r.add(tag, taasStrings(registries[reg][tag])))
    tagsJson.add(reg, r)
  })
  JsonIO.write(`${TAAS_DIR}/tags.json`, tagsJson)

  // items
  const itemTagsById = taasInvert(itemTags)
  const items = []
  $BuiltInRegistries.ITEM.keySet().forEach(loc => {
    const id = String(loc)
    const item = $BuiltInRegistries.ITEM.get(loc)
    const o = new $JsonObject()
    o.addProperty('id', id)
    o.addProperty('max_stack', item.getDefaultMaxStackSize())
    o.add('tags', taasStrings(itemTagsById[id] || []))
    items.push(o)
  })
  JsonIO.write(`${TAAS_DIR}/items.json`, taasArray(items))

  // blocks
  const blockTagsById = taasInvert(blockTags)
  const blocks = []
  $BuiltInRegistries.BLOCK.keySet().forEach(loc => {
    const id = String(loc)
    const block = $BuiltInRegistries.BLOCK.get(loc)
    const o = new $JsonObject()
    o.addProperty('id', id)
    const item = $BuiltInRegistries.ITEM.getKey(block.asItem())
    o.addProperty('item', String(item))
    const states = new $JsonObject()
    const def = new $JsonObject()
    const state = block.defaultBlockState()
    block.getStateDefinition().getProperties().forEach(prop => {
      const values = []
      prop.getPossibleValues().forEach(v => values.push(prop.getName(v)))
      states.add(prop.getName(), taasStrings(values))
      def.addProperty(prop.getName(), String(prop.getName(state.getValue(prop))))
    })
    o.add('states', states)
    o.add('default_state', def)
    o.add('tags', taasStrings(blockTagsById[id] || []))
    blocks.push(o)
  })
  JsonIO.write(`${TAAS_DIR}/blocks.json`, taasArray(blocks))

  // recipes
  const recipes = []
  let failed = 0
  server.getRecipeManager().getRecipes().forEach(holder => {
    const recipe = holder.value()
    const result = $Recipe.CODEC.encodeStart(ops, recipe)
    const json = result.result()
    if (!json.isPresent()) {
      failed++
      return
    }
    const o = new $JsonObject()
    o.addProperty('id', String(holder.id()))
    o.addProperty('type', String($BuiltInRegistries.RECIPE_TYPE.getKey(recipe.getType())))
    o.add('json', json.get())
    recipes.push(o)
  })
  JsonIO.write(`${TAAS_DIR}/recipes.json`, taasArray(recipes))

  // manifest last, so a complete manifest means a complete export
  const mods = []
  $ModList.get().getMods().forEach(info => {
    const m = new $JsonObject()
    m.addProperty('id', String(info.getModId()))
    m.addProperty('version', String(info.getVersion()))
    mods.push(m)
  })
  const manifest = new $JsonObject()
  manifest.addProperty('format', 'taas-export')
  manifest.addProperty('version', 1)
  manifest.addProperty('minecraft', String($SharedConstants.getCurrentVersion().getName()))
  manifest.addProperty('loader', 'neoforge')
  manifest.addProperty('loader_version', String($ModList.get().getModContainerById('neoforge').get().getModInfo().getVersion()))
  manifest.addProperty('exported_at', Date.now())
  manifest.add('mods', taasArray(mods).get('values'))
  JsonIO.write(`${TAAS_DIR}/manifest.json`, manifest)

  console.info(`[taas] exported ${items.length} items, ${blocks.length} blocks, ${recipes.length} recipes ` +
    `(${failed} not serialisable) in ${Date.now() - started} ms`)
}

ServerEvents.loaded(event => {
  try {
    taasExport(event.server)
  } catch (e) {
    console.error(`[taas] export failed: ${e}`)
  }
})

ServerEvents.commandRegistry(event => {
  const { commands: Commands } = event
  event.register(Commands.literal('taas_export')
    .requires(src => src.hasPermission(2))
    .executes(ctx => {
      taasExport(ctx.source.server)
      return 1
    }))
})

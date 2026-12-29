package com.hr13th.deckcontrol

import org.json.JSONObject

data class Key(
    val label: String = "",
    val icon: String = "",
    val bg: String = "",
    val fg: String = "",
    val title: String = "",
    val image: String = "",      // base64-encoded png/jpg/gif
    val imageType: String = "",  // png | jpg | gif
    val font: String = "",       // empty = system default
    val fontSize: Int = 0,       // 0 = auto (scaled to the button)
    val textPos: String = "bc",  // 3x3 cell: tl tc tr ml mc mr bl bc br
)

data class Page(
    val name: String = "Page",
    val keys: List<Key> = emptyList(),
)

object DeckModel {
    /** Parse a `layout` message from the PC into pages of keys. */
    fun parseLayout(json: String): List<Page> {
        val pages = mutableListOf<Page>()
        val root = JSONObject(json)
        val arr = root.optJSONArray("pages") ?: return pages
        for (i in 0 until arr.length()) {
            val p = arr.optJSONObject(i) ?: continue
            val name = p.optString("name", "Page")
            val keys = mutableListOf<Key>()
            val keysArr = p.optJSONArray("keys")
            if (keysArr != null) {
                for (j in 0 until keysArr.length()) {
                    val k = keysArr.optJSONObject(j) ?: continue
                    keys.add(
                        Key(
                            label = k.optString("label", ""),
                            icon = k.optString("icon", ""),
                            bg = k.optString("bg", ""),
                            fg = k.optString("fg", ""),
                            title = k.optString("title", ""),
                            image = k.optString("image", ""),
                            imageType = k.optString("image_type", ""),
                            font = k.optString("font", ""),
                            fontSize = k.optInt("font_size", 0),
                            textPos = k.optString("text_pos", "bc"),
                        )
                    )
                }
            }
            pages.add(Page(name, keys))
        }
        return pages
    }
}
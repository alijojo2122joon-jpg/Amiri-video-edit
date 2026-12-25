package com.amiri.cut.ninja

import com.amiri.cut.core.effects.ColorLooks
import com.amiri.cut.core.model.*
import com.amiri.cut.core.time.FrameTime
import com.amiri.cut.core.timeline.TimelineOps

/** Bounded edits applied only to a newly imported project. No executable scripts. */
data class NinjaEditPlan(
    val startUs: Long = 0L,
    val endUs: Long? = null,
    val speed: Float = 1f,
    val mute: Boolean = false,
    val look: String = "",
    val title: String = "",
    val export: Boolean = false,
) {
    init {
        require(startUs >= 0L && startUs <= 86_400_000_000L)
        require(endUs == null || endUs > startUs && endUs <= 86_400_000_000L)
        require(speed.isFinite() && speed in 0.25f..4f)
        require(look.isEmpty() || ColorLooks.look(look) != null)
        require(title.length <= 300)
    }

    fun apply(project: Project, asset: MediaAsset): Project {
        require(asset.type == MediaType.VIDEO && asset.durationUs > 0) { "Choose a readable video" }
        require(startUs < asset.durationUs && (endUs == null || endUs <= asset.durationUs)) {
            "The selected trim exceeds the video duration"
        }
        val fps = project.settings.fps
        val start = FrameTime.quantize(startUs, fps).coerceAtLeast(0L)
        val end = if (endUs == null) asset.durationUs
            else FrameTime.quantize(endUs, fps).coerceAtMost(asset.durationUs)
        require(end > start && end - start >= (1_000_000L / fps)) { "Trim is shorter than one frame" }
        val (imported, clip) = TimelineOps.appendToMain(project, asset)
        val color = if (look.isNotEmpty())
            listOf(Effect(newId(), "color", props = Props.of("lookAmt" to 1f), opts = mapOf("look" to look)))
        else emptyList()
        val edited = clip.copy(
            sourceInUs = start, sourceOutUs = end, startUs = 0L,
            speed = speed, muted = mute, effects = clip.effects + color,
        )
        var result = TimelineOps.replaceClip(imported, edited) ?: error("Could not apply edit")
        if (title.isNotBlank()) {
            val duration = minOf(edited.durationUs, 3_000_000L)
            if (duration > 0L) result = TimelineOps.addText(result, 0L, title, duration).first
        }
        return result.copy(modifiedAt = System.currentTimeMillis(), playheadUs = 0L)
    }
}

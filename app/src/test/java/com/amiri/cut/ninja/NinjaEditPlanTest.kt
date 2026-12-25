package com.amiri.cut.ninja

import com.amiri.cut.core.model.*
import org.junit.Assert.*
import org.junit.Test

class NinjaEditPlanTest {
    private fun project() = Project(id="p",name="New",createdAt=0L,modifiedAt=0L,
        settings=ProjectSettings(1920,1080,30,"16:9","1080p"),tracks=Project.defaultTracks())
    private fun video() = MediaAsset("v","content://fixture/video",MediaType.VIDEO,"test.mp4",12_000_000L,1920,1080,hasAudio=true)

    @Test fun editsUseRealTimelineAndPreserveOriginal() {
        val p=project()
        val input=video()
        val result=NinjaEditPlan(2_000_000L,8_000_000L,2f,true,"Cinematic Fade","Amiri").apply(p,input)
        val clip=result.tracks.flatMap { it.clips }.single { it.assetId=="v" }
        assertEquals(2_000_000L,clip.sourceInUs)
        assertEquals(8_000_000L,clip.sourceOutUs)
        assertEquals(3_000_000L,clip.durationUs)
        assertTrue(clip.muted)
        assertEquals("Cinematic Fade",clip.effects.single().opts["look"])
        assertEquals("Amiri",result.tracks.flatMap { it.clips }.single { it.text != null }.text!!.text)
        assertEquals(input,result.assets.single())
        assertTrue(p.assets.isEmpty())
        assertTrue(p.tracks.all { it.clips.isEmpty() })
    }

    @Test fun rejectsOutOfRangeTrim() {
        assertThrows(IllegalArgumentException::class.java) { NinjaEditPlan(endUs=15_000_000L).apply(project(),video()) }
    }
    @Test fun rejectsUnrecognizedLookAndInvalidSpeed() {
        assertThrows(IllegalArgumentException::class.java) { NinjaEditPlan(look="shell") }
        assertThrows(IllegalArgumentException::class.java) { NinjaEditPlan(speed=9f) }
        assertThrows(IllegalArgumentException::class.java) { NinjaEditPlan(speed=Float.NaN) }
    }
}

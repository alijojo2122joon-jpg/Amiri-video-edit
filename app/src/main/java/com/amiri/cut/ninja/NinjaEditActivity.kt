package com.amiri.cut.ninja

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.widget.*
import androidx.activity.ComponentActivity
import com.amiri.cut.AmiriCutApp
import com.amiri.cut.MainActivity
import com.amiri.cut.core.model.MediaType
import com.amiri.cut.core.model.Project
import com.amiri.cut.export.ExportQueue
import com.amiri.cut.export.ExportSettings
import com.amiri.cut.media.MediaProbe
import com.amiri.cut.ui.newproject.AutoProject
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import java.io.File
import java.security.MessageDigest

/** In-process navigation; external callers cannot supply an arbitrary existing project id. */
object NinjaEditInbox {
    val projectId = MutableStateFlow<String?>(null)
    fun open(id: String) { projectId.value = id }
    fun consume(id: String) { if (projectId.value == id) projectId.value = null }
}

/** Explicit, certificate-authenticated, user-selected video import and edit. */
class NinjaEditActivity : ComponentActivity() {
    companion object {
        const val ACTION = "com.amiri.cut.action.NINJA_EDIT"
        const val NINJA_PACKAGE = "com.amiri.walle"
        const val NINJA_CERT = "59e4d60c5e20c76a395e11ed5bcab722a93cf21b9a29b4d5c30d678d1f059e2a"
        const val OUTPUT = 731
        const val MAX_COPY = 6L * 1024 * 1024 * 1024
    }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private lateinit var status: TextView
    private lateinit var bar: ProgressBar
    private var prepared: Project? = null
    private val app get() = application as AmiriCutApp

    private fun trustedCaller(): Boolean = runCatching {
        val pkg = callingPackage ?: return false
        if (pkg != NINJA_PACKAGE) return false
        val info = packageManager.getPackageInfo(pkg, PackageManager.GET_SIGNING_CERTIFICATES)
        val sigs = info.signingInfo?.apkContentsSigners ?: return false
        sigs.size == 1 && MessageDigest.getInstance("SHA-256").digest(sigs[0].toByteArray())
            .joinToString("") { "%02x".format(it.toInt() and 255) } == NINJA_CERT
    }.getOrDefault(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent.action != ACTION || !trustedCaller()) { finish(); return }
        val uri = intent.data
        if (uri == null || uri.scheme != "content" ||
            (intent.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION) == 0) { fail("No readable selected video"); return }
        val plan = runCatching {
            val end = intent.getLongExtra("end_us", -1L)
            NinjaEditPlan(
                startUs = intent.getLongExtra("start_us", 0L), endUs = end.takeIf { it >= 0L },
                speed = intent.getFloatExtra("speed", 1f), mute = intent.getBooleanExtra("mute", false),
                look = intent.getStringExtra("look") ?: "", title = intent.getStringExtra("title") ?: "",
                export = intent.getBooleanExtra("export", false),
            )
        }.getOrElse { fail("Invalid Ninja edit plan"); return }
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; setPadding(28, 56, 28, 28); gravity = android.view.Gravity.CENTER
        }
        status = TextView(this).apply { text = "Ninja → Amiri Cut\nPreparing edit…"; textSize = 18f }
        bar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply { max = 100; isIndeterminate = true }
        container.addView(status)
        container.addView(bar, LinearLayout.LayoutParams(-1, 20))
        container.addView(Button(this).apply { text = "Cancel"; setOnClickListener { scope.cancel(); finish() } })
        setContentView(container)
        scope.launch {
            var createdId: String? = null
            try {
                val asset = MediaProbe.probe(app, uri)?.takeIf { it.type == MediaType.VIDEO }
                    ?: error("Cannot read selected video")
                val settings = AutoProject.settingsFor(asset.displayWidth, asset.displayHeight)
                val draft = app.projects.create("Ninja · " + asset.name.take(48), settings)
                createdId = draft.id
                plan.apply(draft, asset)
                val file = withContext(Dispatchers.IO) {
                    val extension = asset.name.substringAfterLast('.', "mp4").lowercase()
                        .takeIf { it.matches(Regex("[a-z0-9]{1,5}")) } ?: "mp4"
                    val dest = File(app.projects.importedMediaDir(draft.id), "source." + extension)
                    val tmp = File(dest.parentFile, "source.part")
                    val sizeHint = runCatching {
                        app.contentResolver.openAssetFileDescriptor(uri, "r")?.use { it.length } ?: -1L
                    }.getOrDefault(-1L)
                    require(sizeHint <= MAX_COPY) { "Selected video is too large" }
                    app.contentResolver.openInputStream(uri)?.use { input ->
                        tmp.outputStream().buffered().use { out ->
                            val buffer = ByteArray(256 * 1024)
                            var total = 0L
                            while (true) {
                                ensureActive()
                                val n = input.read(buffer)
                                if (n < 0) break
                                total += n
                                require(total <= MAX_COPY) { "Selected video is too large" }
                                out.write(buffer, 0, n)
                            }
                            require(total > 0L) { "Empty video" }
                        }
                    } ?: error("Cannot read video")
                    check(tmp.renameTo(dest)) { "Could not save safe project copy" }
                    dest
                }
                val localAsset = asset.copy(uri = Uri.fromFile(file).toString())
                val edited = plan.apply(draft, localAsset)
                app.projects.save(edited)
                prepared = edited
                createdId = null
                status.text = "Edit applied by Amiri Cut ✓"
                bar.isIndeterminate = false
                bar.progress = 100
                if (plan.export) {
                    startActivityForResult(
                        Intent(Intent.ACTION_CREATE_DOCUMENT)
                            .addCategory(Intent.CATEGORY_OPENABLE).setType("video/mp4")
                            .putExtra(Intent.EXTRA_TITLE, "Ninja-edit.mp4"), OUTPUT
                    )
                } else showEditor(false)
            } catch (e: CancellationException) {
                createdId?.let { id -> withContext(NonCancellable + Dispatchers.IO) { app.projects.delete(id) } }
            } catch (e: Exception) {
                createdId?.let { id -> withContext(Dispatchers.IO) { app.projects.delete(id) } }
                fail(e.message?.take(150) ?: "Edit failed")
            }
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != OUTPUT) return
        val p = prepared ?: run { fail("Project unavailable"); return }
        if (resultCode == Activity.RESULT_OK && data?.data != null) {
            val out = data.data!!
            runCatching { contentResolver.takePersistableUriPermission(out, Intent.FLAG_GRANT_WRITE_URI_PERMISSION) }
            val settings = ExportSettings(p.settings.width, p.settings.height, p.settings.fps)
            try {
                val json = app.projects.json.encodeToString(Project.serializer(), p)
                ExportQueue.enqueue(app, p.name, p, settings, out, json)
                showEditor(true)
            } catch (_: Exception) { showEditor(false) }
        } else showEditor(false)
    }

    private fun showEditor(exportQueued: Boolean) {
        val p = prepared ?: run { fail("Project unavailable"); return }
        NinjaEditInbox.open(p.id)
        setResult(Activity.RESULT_OK, Intent().putExtra("project_id", p.id).putExtra("export_queued", exportQueued))
        startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        finish()
    }
    private fun fail(message: String) {
        setResult(Activity.RESULT_CANCELED, Intent().putExtra("error", message))
        Toast.makeText(this, message, Toast.LENGTH_LONG).show()
        finish()
    }
    override fun onDestroy() { scope.cancel(); super.onDestroy() }
}

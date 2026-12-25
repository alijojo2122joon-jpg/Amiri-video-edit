plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
}

android {
    namespace = "com.amiri.cut"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.amiri.cut"
        minSdk = 29
        targetSdk = 35
        versionCode = 23
        versionName = "1.2.0-ninja"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        // Phones (arm64) and the emulator used for automatic tests (x86_64).
    }

    // One APK per CPU type: arm64 for phones, x86_64 only for the automatic emulator test.
    splits {
        abi {
            isEnable = true
            reset()
            include("arm64-v8a", "x86_64")
            isUniversalApk = false
        }
    }

    signingConfigs {
        // Release signing comes from environment variables (CI secrets or your shell).
        // If they are absent, the release build falls back to the debug key so the APK
        // is still installable for personal use. See README → "Release APK".
        create("release") {
            val ksPath = System.getenv("AMIRI_KEYSTORE_PATH")
            if (ksPath != null && file(ksPath).exists()) {
                storeFile = file(ksPath)
                storePassword = System.getenv("AMIRI_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("AMIRI_KEY_ALIAS")
                keyPassword = System.getenv("AMIRI_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            val releaseCfg = signingConfigs.getByName("release")
            signingConfig = if (releaseCfg.storeFile != null) releaseCfg else signingConfigs.getByName("debug")
        }
        debug {
            applicationIdSuffix = ".debug"
            versionNameSuffix = "-debug"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        compose = true
    }
    packaging {
        resources.excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2025.04.01")
    implementation(composeBom)
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    debugImplementation("androidx.compose.ui:ui-tooling")

    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")

    val media3 = "1.6.1"
    implementation("androidx.media3:media3-exoplayer:$media3")
    implementation("androidx.media3:media3-common:$media3")

    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.1")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.8.1")

    // On-device person segmentation for Auto cut-out (offline; model bundled in assets).
    implementation("com.google.mediapipe:tasks-vision:0.10.14")
    // On-device speech enhancement (DTLN voice isolation; models bundled in assets).
    implementation("org.tensorflow:tensorflow-lite:2.16.1")

    testImplementation("junit:junit:4.13.2")
}

// Developer aid: copies the exact Kotlin compile classpath (dependency class jars, R.jar and
// android.jar) into build/compile-classpath so the sources can be type-checked outside Gradle.
tasks.register("exportCompileClasspath") {
    dependsOn("compileDebugKotlin")
    doLast {
        val out = layout.buildDirectory.dir("compile-classpath").get().asFile
        out.deleteRecursively(); out.mkdirs()
        val kc = tasks.named("compileDebugKotlin").get() as org.jetbrains.kotlin.gradle.tasks.KotlinCompile
        val files = kc.libraries.files + android.bootClasspath
        files.filter { it.exists() && it.isFile && it.name.endsWith(".jar") }.forEachIndexed { i, f ->
            f.copyTo(File(out, "%03d-%s-%s".format(i, f.parentFile.name.take(40), f.name)), overwrite = true)
        }
        println("Exported ${out.listFiles()?.size} jars to $out")
    }
}

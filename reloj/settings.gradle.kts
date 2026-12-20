// App del reloj (Wear OS): recibe del telefono las notas de voz de WhatsApp ya escritas y las reproduce en el
// reloj. Mismo applicationId y misma firma que la app del telefono: asi Android los deja hablar entre si.
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "halo-reloj"
include(":app")

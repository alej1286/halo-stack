# Apps for the glasses

Small programs that run on the Halo glasses, installed as independent modules. They are plain Lua for the official
[Brilliant SDK](https://github.com/brilliantlabsAR/brilliant_sdk) (`frame.*`), with nothing specific to Halo Stack, so what
others publish works here and what you make works for them.

Manage them in **Ajustes > Lentes Halo > Apps de los lentes** (same screen on the phone and on the web).

```mermaid
flowchart LR
    G[GitHub link] --> I
    F[File .haloapp .zip .lua] --> I
    N[Write a new one] --> I
    M[Drop it in HaloStack/apps] --> I
    I[Installed, turned off<br/>permissions read from its code] -->|you accept| A[Active]
    A --> E[Runs in the emulator<br/>separate process]
    A --> X[Export .haloapp]
    X --> O[Anyone: official SDK only]
    I --> Q[Removed, recoverable]
    A --> Q
```

## Apps that come with Halo

**Subtítulos en inglés** and **Presentar mi casa** are always in the list, first. They run on the PC instead of being Lua packages, so they are
turned on and off with their switch but cannot be edited, exported or removed. **Probar** turns them on and opens the emulator.

## Add an app

| Way | How |
|---|---|
| GitHub | **Agregar > Desde GitHub**: a project, a folder or one `.lua` file. If it has several programs you choose one |
| File | **Agregar > Desde un archivo**: `.haloapp`, `.zip` or `.lua` |
| Write it | **Agregar > Programar una nueva**: starts from an example that already runs; edit, save and run in the emulator |
| By hand | Copy a folder, `.haloapp`, `.zip` or `.lua` into `HaloStack/apps` on the PC; it shows up in the list |

Every app comes in turned off. Activating it shows what its code really uses (camera, microphone, notifications,
Bluetooth, speaker, motion, files). If its code later changes and uses more, it turns itself off until you accept again.
**Quitar** moves it to `apps/_quitadas`; it can be recovered from the same screen.

## Run it

**Probar** opens it in the PC emulator page: its screen replaces the simulated display, and tap, long press, double tap
and head tap go to the app. With the virtual glasses on, the phone camera and microphone feed it if it has that
permission. Choose *Halo (asistente)* in the page to go back.

Loading apps onto real glasses is not available yet: it has not been tested on hardware.

## What is compatible

| | Import | Export |
|---|---|---|
| Lua programs for the SDK | Yes, unchanged | Yes |
| Full phone or Python apps | Only their Lua part; the host program has to be adapted | A `run.py` launcher is included |
| Noa mini-apps | No: they live on Brilliant Labs' server and have no file export | No |

Many SDK examples wait for data from their own phone or PC program. They run, but may show little alone; the app says so.

## Package format (`halo-app/1`)

A `.haloapp` is a `.zip` with:

| File | Content |
|---|---|
| `app.json` | `format`, `name`, `version`, `author`, `description`, `license`, `entry`, `permissions`, `sdk_libs`, `source` |
| `main.lua` (or `entry`) and other `.lua` | The program |
| `run.py` | Runs it with the official SDK only: `python run.py` (glasses) or `python run.py --emulator` |
| `README.md`, `LICENSE` | Added when missing / kept when present |

Standard SDK libraries (`data.min`, `camera.min`...) are not packed; whoever runs the app supplies them. The glasses have
about 120 KB for Lua files. Respect the license of what you share.

## Isolation

Apps run in a separate process with the official emulator (`halo-emulator`, downloaded by uv the first time), without the
brain's environment variables. Their Lua has no Python, operating system or file access outside a temporary copy. Python
files inside a package are never executed by Halo Stack.

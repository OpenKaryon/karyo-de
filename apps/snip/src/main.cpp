// SPDX-License-Identifier: GPL-3.0-or-later
// karyo-snip: Karyo Snipping Tool.
//   karyo-snip            the window: New, markup, Save
//   karyo-snip --region --edit   select and edit (Print Screen)
//   karyo-snip --region   quick capture (Super+Shift+S)
//   karyo-snip --screen   every screen at once (Ctrl+Print Screen)
//   karyo-snip PICTURE    marks up a picture
// --edit opens the editor without saving or copying the unedited image.
// Quick captures are copied, saved and announced; the notice can open them.
// In an editor opened by a capture, Copy also saves and closes.
#include "capture.h"
#include "overlay.h"
#include "snipwindow.h"

#include <karyo/ui/style.h>

#include <QApplication>
#include <QClipboard>
#include <QLibraryInfo>
#include <QLocale>
#include <QPointer>
#include <QMessageBox>
#include <QCommandLineParser>
#include <QLockFile>
#include <QStandardPaths>
#include <QTranslator>
#include <wayland-client.h>

#include <cstdio>
#include <memory>

namespace {

// Ends a capture's process unless its editor is open or the copied picture still
// depends on it; then the next copy made elsewhere lets it go.
void quitWhenIdle()
{
    for (QWidget *widget : QApplication::topLevelWidgets()) {
        if (qobject_cast<SnipWindow *>(widget))
            return; // Its destruction asks again.
    }
    if (!Capture::holdsClipboard()) {
        QCoreApplication::quit();
        return;
    }
    // Queued: the clipboard may announce a change before it gives up ownership.
    QObject::connect(QGuiApplication::clipboard(), &QClipboard::dataChanged, qApp, quitWhenIdle,
                     static_cast<Qt::ConnectionType>(Qt::QueuedConnection | Qt::SingleShotConnection));
}

SnipWindow *newCaptureEditor()
{
    auto *window = new SnipWindow;
    window->setAttribute(Qt::WA_DeleteOnClose);
    window->closeOnCopy();
    QObject::connect(window, &QObject::destroyed, qApp, quitWhenIdle);
    return window;
}

// After the overlay: copy, save, announce, and wait for the notice.
void deliver(const QImage &image, bool edit)
{
    const QString path = Capture::newPath();
    if (edit) {
        SnipWindow *window = newCaptureEditor();
        window->showCapture(image, path, false);
        window->show();
        return;
    }
    QString error;
    if (!Capture::save(image, path, &error)) {
        std::fprintf(stderr, "karyo-snip: %s\n", qPrintable(error));
        QMessageBox::warning(nullptr, QApplication::translate("SnipWindow", "Snipping Tool"), error);
    }
    Capture::copy(image);
    auto *notice = new ScreenshotNotice(path, qApp);
    auto window = std::make_shared<QPointer<SnipWindow>>();
    QObject::connect(notice, &ScreenshotNotice::markupRequested, qApp, [window, image, path] {
        if (!*window)
            *window = newCaptureEditor();
        (*window)->showCapture(image, path);
        (*window)->show();
    });
    QObject::connect(notice, &ScreenshotNotice::finished, qApp, quitWhenIdle);
}

int run(QApplication &app)
{
    QApplication::setApplicationName(QStringLiteral("karyo-snip"));
    QApplication::setOrganizationName(QStringLiteral("openkaryon"));
    // Public Wayland identity; Karyo supplies client-side decorations.
    QApplication::setDesktopFileName(QStringLiteral("karyo-snip"));
    Karyo::Ui::applyStyle();

    QTranslator qtTranslator;
    if (qtTranslator.load(QLocale(), QStringLiteral("qtbase"), QStringLiteral("_"),
                          QLibraryInfo::path(QLibraryInfo::TranslationsPath)))
        QApplication::installTranslator(&qtTranslator);
    QTranslator translator;
    if (translator.load(QLocale(), QStringLiteral("karyo-snip"), QStringLiteral("_"), QStringLiteral(":/i18n")))
        QApplication::installTranslator(&translator);

    QCommandLineParser parser;
    parser.setApplicationDescription(QApplication::translate("SnipWindow", "Capture and annotate screenshots"));
    parser.addHelpOption();
    parser.addOption({QStringLiteral("region"), QStringLiteral("Select a rectangle")});
    parser.addOption({QStringLiteral("screen"), QStringLiteral("Capture all screens")});
    parser.addOption({QStringLiteral("window"), QStringLiteral("Click a window to capture")});
    parser.addOption({QStringLiteral("edit"), QStringLiteral("Open the editor after capturing")});
    parser.addPositionalArgument(QStringLiteral("picture"), QStringLiteral("Picture to annotate"), QStringLiteral("[picture]"));
    parser.process(app);
    const int captureModes = int(parser.isSet(QStringLiteral("region"))) + int(parser.isSet(QStringLiteral("screen")))
                           + int(parser.isSet(QStringLiteral("window")));
    if (captureModes > 1 || parser.positionalArguments().size() > 1
        || (captureModes && !parser.positionalArguments().isEmpty()))
        parser.showHelp(2);
    const QString mode = parser.positionalArguments().value(0);
    if (captureModes) {
        QLockFile captureLock(QStandardPaths::writableLocation(QStandardPaths::RuntimeLocation)
                              + QStringLiteral("/openkaryon-snip-capture.lock"));
        captureLock.setStaleLockTime(0);
        if (!captureLock.tryLock())
            return 0;
        const bool edit = parser.isSet(QStringLiteral("edit"));
        QApplication::setQuitOnLastWindowClosed(false);
        if (parser.isSet(QStringLiteral("screen"))) {
            QString error;
            const QImage image = Capture::grab(nullptr, &error);
            if (image.isNull()) {
                std::fprintf(stderr, "karyo-snip: %s\n", qPrintable(error));
                return 1;
            }
            captureLock.unlock();
            deliver(image, edit);
            return QApplication::exec();
        }
        Snipper snipper;
        QObject::connect(&snipper, &Snipper::captured, qApp, [&captureLock, edit](const QImage &image) {
            captureLock.unlock();
            deliver(image, edit);
        });
        QObject::connect(&snipper, &Snipper::cancelled, qApp, &QCoreApplication::quit);
        if (!snipper.start(parser.isSet(QStringLiteral("window")))) {
            std::fprintf(stderr, "karyo-snip: %s\n", qPrintable(snipper.error()));
            QMessageBox::warning(nullptr, QApplication::translate("SnipWindow", "Snipping Tool"), snipper.error());
            return 1;
        }
        return QApplication::exec();
    }

    SnipWindow window;
    if (!mode.isEmpty() && !window.openFile(mode))
        std::fprintf(stderr, "karyo-snip: %s is not a picture\n", qPrintable(mode));
    window.show();
    return QApplication::exec();
}

} // namespace

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    const int result = run(app);

    // Qt 6.8 can stop its default Wayland reader with a read still prepared,
    // leaving the frame thread stuck in wl_display_read_events at shutdown.
    // Finish a read while both threads are alive. Use a private queue so this
    // cannot dispatch more window or clipboard callbacks after the last editor.
    auto *native = app.nativeInterface<QNativeInterface::QWaylandApplication>();
    if (auto *display = native ? native->display() : nullptr) {
        if (auto *queue = wl_display_create_queue(display)) {
            wl_display_roundtrip_queue(display, queue);
            wl_event_queue_destroy(queue);
        }
    }
    return result;
}

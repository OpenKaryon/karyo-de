// SPDX-License-Identifier: GPL-3.0-or-later
// Test-only library. qt-dialogs.py preloads it into the unmodified dialog helper,
// where it operates the real widgets and records what they show. It is never
// installed with the runtime, and the helper has no test mode of its own.
//
//   KARYO_DIALOG_PROBE_REPORT  file that receives one JSON line for each window
//   KARYO_DIALOG_PROBE_ACTION  "cancel" or "choose", for the file picker
//   KARYO_DIALOG_PROBE_NAME    file name to type before "choose" presses Open
#include <QApplication>
#include <QByteArray>
#include <QCoreApplication>
#include <QDialog>
#include <QDialogButtonBox>
#include <QDir>
#include <QFile>
#include <QFileDialog>
#include <QIcon>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLineEdit>
#include <QMessageBox>
#include <QPushButton>
#include <QTimer>

#include <unistd.h>

namespace {

void record(const QJsonObject &entry)
{
    QFile file(QFile::decodeName(qgetenv("KARYO_DIALOG_PROBE_REPORT")));
    if (!file.open(QIODevice::WriteOnly | QIODevice::Append))
        _exit(98);
    file.write(QJsonDocument(entry).toJson(QJsonDocument::Compact) + '\n');
}

[[noreturn]] void fail(const char *reason)
{
    QJsonObject entry;
    entry.insert("failure", QString::fromUtf8(reason));
    record(entry);
    _exit(97);
}

void describe(const QDialog *dialog)
{
    QFile status(QStringLiteral("/proc/self/status"));
    if (!status.open(QIODevice::ReadOnly))
        fail("The process status is not readable");
    QJsonObject entry{
        {"class", QString::fromLatin1(dialog->metaObject()->className())},
        {"title", dialog->windowTitle()},
        {"application", QCoreApplication::applicationName()},
        {"desktop", QGuiApplication::desktopFileName()},
        {"icon", !QApplication::windowIcon().isNull()},
        {"platform", QGuiApplication::platformName()},
        {"status", QString::fromUtf8(status.readAll())},
    };
    if (const auto *picker = qobject_cast<const QFileDialog *>(dialog)) {
        entry.insert("directory", picker->directory().absolutePath());
        entry.insert("filters", QJsonArray::fromStringList(picker->nameFilters()));
        entry.insert("existing_file", picker->fileMode() == QFileDialog::ExistingFile
                                          && picker->acceptMode() == QFileDialog::AcceptOpen);
    } else if (const auto *box = qobject_cast<const QMessageBox *>(dialog)) {
        entry.insert("text", box->text());
        entry.insert("plain", box->textFormat() == Qt::PlainText);
        entry.insert("critical", box->icon() == QMessageBox::Critical);
    }
    record(entry);
}

QDialog *visibleDialog()
{
    const QWidgetList widgets = QApplication::topLevelWidgets();
    for (QWidget *widget : widgets) {
        auto *dialog = qobject_cast<QDialog *>(widget);
        if (dialog && dialog->isVisible())
            return dialog;
    }
    return nullptr;
}

// Returns the button to press, or nothing while the picker still reads the directory.
QAbstractButton *pickerButton(QFileDialog *picker)
{
    const auto *buttons = picker->findChild<QDialogButtonBox *>();
    auto *edit = picker->findChild<QLineEdit *>(QStringLiteral("fileNameEdit"));
    if (!buttons || !edit)
        fail("The picker is not made of Qt widgets");
    const QByteArray action = qgetenv("KARYO_DIALOG_PROBE_ACTION");
    if (action == "cancel")
        return buttons->button(QDialogButtonBox::Cancel);
    if (action != "choose")
        fail("Unexpected file picker");
    QPushButton *open = buttons->button(QDialogButtonBox::Open);
    if (!open)
        fail("The picker has no Open button");
    const QString name = QFile::decodeName(qgetenv("KARYO_DIALOG_PROBE_NAME"));
    if (edit->text() != name || !open->isEnabled()) {
        edit->clear();
        edit->setText(name);
    }
    return open->isEnabled() ? open : nullptr;
}

void start()
{
    if (qEnvironmentVariableIsEmpty("KARYO_DIALOG_PROBE_REPORT"))
        return;
    QCoreApplication *application = QCoreApplication::instance();
    auto *poll = new QTimer(application);
    QObject::connect(poll, &QTimer::timeout, poll, [poll, described = false]() mutable {
        QDialog *dialog = visibleDialog();
        if (!dialog)
            return;
        if (!described) {
            describe(dialog);
            described = true;
        }
        QAbstractButton *button = nullptr;
        if (auto *picker = qobject_cast<QFileDialog *>(dialog)) {
            button = pickerButton(picker);
            if (!button)
                return;
        } else if (auto *box = qobject_cast<QMessageBox *>(dialog)) {
            button = box->button(QMessageBox::Ok);
        }
        if (!button)
            fail("The window has no expected button");
        poll->stop();
        button->click();
    });
    poll->start(50);
    // Also ends a helper that shows no window or opens an unexpected second one.
    QTimer::singleShot(20000, application, [] { fail("The window did not finish in time"); });
}

} // namespace

Q_COREAPP_STARTUP_FUNCTION(start)

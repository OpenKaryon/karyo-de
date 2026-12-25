// SPDX-License-Identifier: GPL-3.0-or-later
// The two windows of karyo-win32. Its launcher starts this program by a fixed path:
//
//   karyo-win32-dialog choose DIRECTORY
//       Writes the chosen absolute path and one NUL byte to standard output.
//       A path can contain newlines. Cancellation writes nothing. Both exit with 0.
//   karyo-win32-dialog error
//       Shows the UTF-8 message from standard input as plain text.
//
// Exit status 1 is a failed write of the chosen path. Status 2 is a request that was
// refused before any window. Launch policy and Wine stay in the launcher.
#include <QApplication>
#include <QByteArray>
#include <QFile>
#include <QFileDialog>
#include <QIcon>
#include <QMessageBox>
#include <QString>
#include <QStyle>

#include <cerrno>
#include <cstdio>
#include <cstring>
#include <optional>
#include <unistd.h>

namespace {

// The launcher shortens longer messages to this size, see MESSAGE_LIMIT there.
constexpr qsizetype maximumMessage = 64 * 1024;

bool ordinaryUser()
{
    return getuid() != 0 && getuid() == geteuid() && getgid() == getegid();
}

std::optional<QString> readMessage()
{
    QByteArray data;
    char buffer[4096];
    while (data.size() <= maximumMessage) {
        const ssize_t count = ::read(STDIN_FILENO, buffer, sizeof buffer);
        if (count < 0 && errno == EINTR)
            continue;
        if (count < 0)
            return std::nullopt;
        if (count == 0)
            break;
        data.append(buffer, count);
    }
    if (data.isEmpty() || data.size() > maximumMessage)
        return std::nullopt;
    // Invalid or incomplete sequences do not survive the round trip.
    const QString message = QString::fromUtf8(data);
    if (message.toUtf8() != data)
        return std::nullopt;
    return message;
}

bool writePath(const QString &path)
{
    QByteArray data = path.toUtf8();
    data.append('\0');
    qsizetype written = 0;
    while (written < data.size()) {
        const ssize_t count = ::write(STDOUT_FILENO, data.constData() + written,
                                      size_t(data.size() - written));
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0)
            return false;
        written += count;
    }
    return true;
}

int refuse(const char *reason)
{
    std::fprintf(stderr, "karyo-win32-dialog: %s\n", reason);
    return 2;
}

} // namespace

int main(int argc, char **argv)
{
    if (!ordinaryUser())
        return refuse("an ordinary user is required");
    const bool choosing = argc == 3 && std::strcmp(argv[1], "choose") == 0;
    const bool reporting = argc == 2 && std::strcmp(argv[1], "error") == 0;
    if (!choosing && !reporting)
        return refuse("expected 'choose DIRECTORY' or 'error'");

    std::optional<QString> message;
    if (reporting) {
        message = readMessage();
        if (!message)
            return refuse("expected a UTF-8 message of 1 to 65536 bytes");
    }

    // Qt sees the launcher's name, which X11 publishes as the window instance,
    // and does not interpret this program's arguments as its own options.
    char name[] = "karyo-win32";
    char *arguments[] = {name, nullptr};
    int count = 1;
    QApplication application(count, arguments);
    QApplication::setApplicationName(QStringLiteral("Приложения Windows — Karyo"));
    QApplication::setDesktopFileName(QStringLiteral("karyo-win32"));
    QApplication::setWindowIcon(
        QIcon::fromTheme(QStringLiteral("application-x-ms-dos-executable"),
                         QApplication::style()->standardIcon(QStyle::SP_ComputerIcon)));

    if (choosing) {
        const QString path = QFileDialog::getOpenFileName(
            nullptr, QStringLiteral("Запустить приложение Windows"), QFile::decodeName(argv[2]),
            QStringLiteral("Приложения и установщики Windows (*.exe *.EXE *.msi *.MSI)"));
        return path.isEmpty() || writePath(path) ? 0 : 1;
    }

    QMessageBox box;
    box.setIcon(QMessageBox::Critical);
    box.setWindowTitle(QStringLiteral("Не удалось запустить приложение Windows"));
    // File names are part of the message and must not be read as markup.
    box.setTextFormat(Qt::PlainText);
    box.setText(*message);
    box.setStandardButtons(QMessageBox::Ok);
    box.exec();
    return 0;
}

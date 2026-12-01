// SPDX-License-Identifier: GPL-3.0-or-later
#include "userdialog.h"
#include "profilecontrol.h"
#include <karyo/ui/icons.h>
#include <karyo/ui/theme.h>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QRegularExpression>
#include <QToolButton>
#include <QVBoxLayout>

void showNewUserDialog(QWidget *parent, ProfileControl *control)
{
    auto *dialog = new QDialog(parent);
    dialog->setObjectName(QStringLiteral("createUserDialog"));
    dialog->setAttribute(Qt::WA_DeleteOnClose);
    dialog->setWindowTitle(QObject::tr("Add user"));
    dialog->setMinimumWidth(440);
    auto *layout = new QVBoxLayout(dialog);
    auto *fields = new QWidget(dialog);
    auto *form = new QFormLayout(fields);
    form->setContentsMargins(0, 0, 0, 0);
    auto *display = new QLineEdit(fields);
    display->setObjectName(QStringLiteral("newUserDisplayName"));
    display->setMaxLength(80);
    auto *login = new QLineEdit(fields);
    login->setObjectName(QStringLiteral("newUserLogin"));
    login->setMaxLength(31);
    form->addRow(QObject::tr("Display name"), display);
    form->addRow(QObject::tr("Login and home folder name"), login);
    auto passwordRow = [=](const QString &caption, const QString &objectName) {
        auto *row = new QWidget(fields);
        auto *line = new QHBoxLayout(row);
        line->setContentsMargins(0, 0, 0, 0);
        auto *password = new QLineEdit(row);
        password->setObjectName(objectName);
        password->setMaxLength(256);
        password->setEchoMode(QLineEdit::Password);
        auto *eye = new QToolButton(row);
        eye->setObjectName(objectName + QStringLiteral("Eye"));
        eye->setIcon(QIcon(Karyo::Ui::icon(QStringLiteral("eye"), 18,
            Karyo::Ui::Theme::current().text, dialog->devicePixelRatioF())));
        eye->setAccessibleName(QObject::tr("Hold to show password"));
        QObject::connect(eye, &QToolButton::pressed, password, [=] { password->setEchoMode(QLineEdit::Normal); });
        QObject::connect(eye, &QToolButton::released, password, [=] { password->setEchoMode(QLineEdit::Password); });
        line->addWidget(password, 1);
        line->addWidget(eye);
        form->addRow(caption, row);
        return password;
    };
    auto *password = passwordRow(QObject::tr("Password"), QStringLiteral("newUserPassword"));
    auto *confirm = passwordRow(QObject::tr("Repeat password"), QStringLiteral("newUserConfirmation"));
    auto *role = new QComboBox(fields);
    role->setObjectName(QStringLiteral("newUserRole"));
    role->addItem(QObject::tr("Standard user"));
    role->addItem(QObject::tr("Administrator"));
    form->addRow(QObject::tr("Account type"), role);
    layout->addWidget(fields);
    auto *status = new QLabel(QObject::tr("This user gets a separate Home workspace. Existing users' data is kept."), dialog);
    status->setObjectName(QStringLiteral("newUserStatus"));
    status->setWordWrap(true);
    layout->addWidget(status);
    auto *buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, dialog);
    buttons->button(QDialogButtonBox::Ok)->setText(QObject::tr("Create user"));
    layout->addWidget(buttons);
    QObject::connect(buttons, &QDialogButtonBox::rejected, dialog, &QDialog::reject);
    QObject::connect(buttons, &QDialogButtonBox::accepted, dialog, [=] {
        static const QRegularExpression names(QStringLiteral("\\A[a-z][a-z0-9_-]{0,30}\\z"));
        const QString label = display->text().trimmed();
        if (label.isEmpty() || label.contains(QLatin1Char(':')) || label.contains(QLatin1Char(','))) {
            status->setText(QObject::tr("Enter a display name without colons or commas."));
            return;
        }
        if (!names.match(login->text()).hasMatch()) {
            status->setText(QObject::tr("Use a lower-case login with letters, digits, underscores or dashes."));
            return;
        }
        if (password->text().isEmpty() || password->text() != confirm->text()) {
            status->setText(QObject::tr("Enter the same non-empty password twice."));
            return;
        }
        auto *job = control->addUser(login->text(), label, password->text().toUtf8(), role->currentIndex() == 1);
        password->clear();
        confirm->clear();
        fields->setEnabled(false);
        buttons->setEnabled(false);
        status->setText(QObject::tr("Creating user… Administrator authorization may be requested."));
        QObject::connect(job, &ProfileCommand::finished, dialog, [=](ProfileCommand::Result result) {
            if (result == ProfileCommand::Success) {
                dialog->accept();
                return;
            }
            buttons->setEnabled(true);
            const bool retained = result == ProfileCommand::Retained || result == ProfileCommand::Uncertain;
            fields->setEnabled(!retained);
            buttons->button(QDialogButtonBox::Ok)->setEnabled(!retained);
            status->setText(job->message());
        });
    });
    display->setFocus();
    dialog->open();
}

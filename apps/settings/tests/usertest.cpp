// SPDX-License-Identifier: GPL-3.0-or-later
#include "userdialog.h"
#include "profilecontrol.h"
#include <QDialog>
#include <QDialogButtonBox>
#include <QComboBox>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLineEdit>
#include <QPushButton>
#include <QTemporaryDir>
#include <QToolButton>
#include <QWidget>
#include <QtTest>

class UserDialogTest : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void standardRoleValidationAndPasswordTransport() {
        QTemporaryDir root;
        const QString program = root.filePath("accounts");
        const QString output = root.filePath("request.json");
        QFile file(program);
        QVERIFY(file.open(QIODevice::WriteOnly));
        const QByteArray script = "#!/usr/bin/python3\nimport sys,json\nfrom pathlib import Path\n"
            "args=sys.argv[1:]\nPath(" + QJsonDocument(QJsonArray{output}).toJson(QJsonDocument::Compact).mid(1).chopped(1)
            + ").write_text(json.dumps({'args':args,'input':sys.stdin.read()}))\n"
              "print(json.dumps({'user':args[1]}))\n";
        QCOMPARE(file.write(script), script.size());
        file.close();
        QVERIFY(file.setPermissions(QFile::ReadOwner|QFile::WriteOwner|QFile::ExeOwner));
        ProfileControl control(nullptr, program);
        QWidget parent;
        showNewUserDialog(&parent, &control);
        auto *dialog = parent.findChild<QDialog *>("createUserDialog");
        QVERIFY(dialog);
        auto *display = dialog->findChild<QLineEdit *>("newUserDisplayName");
        auto *login = dialog->findChild<QLineEdit *>("newUserLogin");
        auto *password = dialog->findChild<QLineEdit *>("newUserPassword");
        auto *confirmation = dialog->findChild<QLineEdit *>("newUserConfirmation");
        auto *role = dialog->findChild<QComboBox *>("newUserRole");
        auto *eye = dialog->findChild<QToolButton *>("newUserPasswordEye");
        auto *buttons = dialog->findChild<QDialogButtonBox *>();
        QVERIFY(display && login && password && confirmation && role && eye && buttons);
        QCOMPARE(role->currentIndex(), 0);
        display->setText("Another person"); login->setText("another_person");
        password->setText("ordinary fixture password"); confirmation->setText("different");
        eye->pressed(); QCOMPARE(password->echoMode(), QLineEdit::Normal);
        eye->released(); QCOMPARE(password->echoMode(), QLineEdit::Password);
        buttons->button(QDialogButtonBox::Ok)->click();
        QVERIFY(!QFile::exists(output));
        confirmation->setText(password->text());
        buttons->button(QDialogButtonBox::Ok)->click();
        QTRY_VERIFY(QFile::exists(output));
        QFile result(output); QVERIFY(result.open(QIODevice::ReadOnly));
        const auto request = QJsonDocument::fromJson(result.readAll()).object();
        const auto args = request.value("args").toArray();
        QCOMPARE(args.first().toString(), QString("user-add"));
        QVERIFY(!args.contains("--administrator"));
        QCOMPARE(request.value("input").toString(), QString("ordinary fixture password\n"));
        QVERIFY(!QJsonDocument(args).toJson().contains("ordinary fixture password"));
        QTRY_VERIFY(parent.findChild<QDialog *>("createUserDialog") == nullptr);
    }
};
QTEST_MAIN(UserDialogTest)
#include "usertest.moc"

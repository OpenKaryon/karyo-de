// SPDX-License-Identifier: GPL-3.0-or-later
#include "calcpage.h"
#include <QAbstractButton>
#include <QApplication>
#include <QLineEdit>
#include <QScrollArea>
#include <QTemporaryDir>
#include <QtTest>

class CalcPageTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void keyboardEvaluationAndSharedHistory()
    {
        History history;
        CalcPage standard(false, &history);
        standard.show();
        auto *entry = standard.findChild<QLineEdit *>();
        QVERIFY(entry);
        entry->setText("50+10%");
        QTest::keyClick(entry, Qt::Key_Return);
        QCOMPARE(history.entries().size(), 1);
        QCOMPARE(history.entries().first().result, QStringLiteral("55"));
        entry->setText("1/0");
        QTest::keyClick(entry, Qt::Key_Return);
        QCOMPARE(history.entries().size(), 1);
        CalcPage scientific(true, &history);
        scientific.show();
        auto *advanced = scientific.findChild<QLineEdit *>();
        QVERIFY(advanced);
        advanced->setText("2^3^2");
        QTest::keyClick(advanced, Qt::Key_Return);
        QCOMPARE(history.entries().size(), 2);
        QCOMPARE(history.entries().first().result, QStringLiteral("512"));
        history.clear();
        QVERIFY(history.entries().isEmpty());
    }

    void resultsGoOnUnrounded()
    {
        History history;
        CalcPage page(true, &history);
        page.show();
        auto *entry = page.findChild<QLineEdit *>();
        QVERIFY(entry);

        type(entry, "1/3\r");
        QCOMPARE(entry->text(), QStringLiteral("0.333333333333"));
        type(entry, "\r*3\r");  // a repeated Enter keeps the value too
        QCOMPARE(entry->text(), QStringLiteral("1"));
        QCOMPARE(history.entries().size(), 2);
        QCOMPARE(history.entries().first().expression, QStringLiteral("0.333333333333×3"));

        type(entry, "2");
        for (const QString &key : {QStringLiteral("√x"), QStringLiteral("="), QStringLiteral("±"),
                                   QStringLiteral("x²"), QStringLiteral("=")})
            QVERIFY(press(page, key));
        QCOMPARE(entry->text(), QStringLiteral("2"));

        type(entry, "2^60\r-2^60\r");
        QCOMPARE(entry->text(), QStringLiteral("0"));
        type(entry, "0.1+0.2\r-0.3\r");  // but not the binary noise
        QCOMPARE(entry->text(), QStringLiteral("0"));

        // Digits typed by hand are just what they say.
        type(entry, "1/3\r");
        QTest::keyClick(entry, Qt::Key_Escape);
        type(entry, "0.333333333333*3\r");
        QCOMPARE(entry->text(), QStringLiteral("0.999999999999"));
    }

    void historyRecallsTheUnroundedResult()
    {
        History history;
        CalcPage standard(false, &history);
        CalcPage scientific(true, &history);
        standard.show();
        scientific.show();
        auto *entry = standard.findChild<QLineEdit *>();
        type(entry, "1/3\r7*8\r");
        QCOMPARE(history.entries().size(), 2);

        auto *scroll = scientific.findChild<QScrollArea *>();
        QVERIFY(scroll && scroll->widget());
        QTest::mouseClick(scroll->widget(), Qt::LeftButton, Qt::NoModifier, QPoint(20, 100));  // the older row
        auto *recalled = scientific.findChild<QLineEdit *>();
        QCOMPARE(recalled->text(), QStringLiteral("0.333333333333"));
        type(recalled, "*3\r");
        QCOMPARE(recalled->text(), QStringLiteral("1"));
    }

    void negativeResultIsTheWholeOperand()
    {
        History history;
        CalcPage page(true, &history);
        page.show();
        auto *entry = page.findChild<QLineEdit *>();
        type(entry, "2-6\r^2\r");
        QCOMPARE(entry->text(), QStringLiteral("16"));
        QCOMPARE(history.entries().first().expression, QStringLiteral("(−4)^2"));
        type(entry, "2-6\r");
        QVERIFY(press(page, QStringLiteral("xʸ")));
        type(entry, "2\r");
        QCOMPARE(entry->text(), QStringLiteral("16"));
        type(entry, "2-6\r-1\r");
        QCOMPARE(entry->text(), QStringLiteral("−5"));
    }

    void keysWrapTheWholeOperand_data()
    {
        QTest::addColumn<QString>("typed");
        QTest::addColumn<QStringList>("keys");
        QTest::addColumn<QString>("expression");
        QTest::addColumn<QString>("result");
        const QString negate = QStringLiteral("±");
        QTest::newRow("positive from typed negative") << "-5" << QStringList{negate} << "5" << "5";
        QTest::newRow("negated sum") << "(-2+3)" << QStringList{negate} << "(−(−2+3))" << "−1";
        QTest::newRow("negated twice") << "5-3" << QStringList{negate, negate} << "5−3" << "2";
        QTest::newRow("negated and squared") << "5" << QStringList{negate, QStringLiteral("x²")} << "(−5)²" << "25";
        QTest::newRow("negated percentage") << "50+10%" << QStringList{negate} << "50+(−10)%" << "45";
        QTest::newRow("exponent") << "1.5e-7" << QStringList{QStringLiteral("¹⁄ₓ")} << "(1÷(1.5e−7))"
                                  << "6666666.66667";
        QTest::newRow("squared group") << "(1+2)" << QStringList{QStringLiteral("x²"), QStringLiteral("√x")}
                                       << "√((1+2)²)" << "3";
    }

    void keysWrapTheWholeOperand()
    {
        QFETCH(QString, typed);
        QFETCH(QStringList, keys);
        QFETCH(QString, expression);
        QFETCH(QString, result);
        History history;
        CalcPage page(false, &history);
        page.show();
        auto *entry = page.findChild<QLineEdit *>();
        type(entry, typed);
        for (const QString &key : keys)
            QVERIFY(press(page, key));
        QCOMPARE(entry->text(), expression);
        type(entry, "\r");
        QCOMPARE(entry->text(), result);
    }

    void typingAfterResultsAndErrors()
    {
        History history;
        CalcPage page(false, &history);
        page.show();
        auto *entry = page.findChild<QLineEdit *>();
        type(entry, "50+5\r,5\r");  // a decimal comma starts a number, like a point
        QCOMPARE(entry->text(), QStringLiteral("0.5"));
        QTest::keyClick(entry, Qt::Key_Escape);
        type(entry, "1/0\r");
        QCOMPARE(entry->text(), QStringLiteral("1÷0"));
        QTest::keyClick(entry, Qt::Key_Backspace);
        type(entry, "4\r");
        QCOMPARE(entry->text(), QStringLiteral("0.25"));
    }

private:
    // Types the text; \r is the Enter key.
    static void type(QLineEdit *entry, const QString &text)
    {
        for (QChar c : text) {
            if (c == QLatin1Char('\r'))
                QTest::keyClick(entry, Qt::Key_Return);
            else
                QTest::keyClick(entry, c.toLatin1());
        }
    }

    static bool press(const CalcPage &page, const QString &label)
    {
        for (QAbstractButton *button : page.findChildren<QAbstractButton *>()) {
            if (button->text() == label) {
                button->click();
                return true;
            }
        }
        return false;
    }
};
int main(int argc, char **argv)
{
    QTemporaryDir configuration;
    if (!configuration.isValid()) return 1;
    qputenv("XDG_CONFIG_HOME", configuration.path().toUtf8());
    QApplication app(argc, argv);
    CalcPageTest test;
    return QTest::qExec(&test, argc, argv);
}
#include "calcpagetest.moc"

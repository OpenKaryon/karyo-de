// SPDX-License-Identifier: GPL-3.0-or-later
#include "profilecontrol.h"

#include <QJsonArray>
#include <QJsonObject>
#include <QLoggingCategory>
#include <QRegularExpression>
#include <QSet>
#include <QStandardPaths>

#include <utility>

namespace
{
Q_LOGGING_CATEGORY(profileInteraction, "karyo.shell.profiles", QtWarningMsg)

constexpr qsizetype ResponseLimit = 256 * 1024;

bool accountName(const QString &name)
{
    static const QRegularExpression pattern(QStringLiteral("\\A[A-Za-z_][A-Za-z0-9_.-]*\\$?\\z"));
    return name.size() <= 32 && pattern.match(name).hasMatch();
}

bool virtualTerminal(const QJsonValue &value)
{
    return value.isDouble() && value.toDouble() == value.toInt() && value.toInt() >= 1 && value.toInt() <= 63;
}
}

ProfileCommand::ProfileCommand(Operation operation, const QString &program, const QStringList &arguments,
    QByteArray input, int timeout, bool busy, QObject *parent)
    : QObject(parent)
    , m_operation(operation)
    , m_program(program)
    , m_arguments(arguments)
    , m_input(std::move(input))
{
    m_elapsed.start();
    m_timer.setSingleShot(true);
    connect(&m_timer, &QTimer::timeout, this,
        [this]
        {
            qCDebug(profileInteraction) << "deadline" << int(m_operation) << m_elapsed.elapsed();
            m_interrupted = true;
            clearInput();
            m_process.kill();
        });
    connect(&m_process, &QProcess::started, this,
        [this]
        {
            if (!m_input.isEmpty())
                m_process.write(m_input);
            clearInput();
            m_process.closeWriteChannel();
        });
    connect(&m_process, &QProcess::readyReadStandardOutput, this, &ProfileCommand::consume);
    connect(&m_process, &QProcess::readyReadStandardError, this, &ProfileCommand::consume);
    connect(&m_process, &QProcess::errorOccurred, this,
        [this](QProcess::ProcessError error)
        {
            qCDebug(profileInteraction) << "process-error" << int(m_operation) << int(error)
                                        << m_elapsed.elapsed();
            if (error == QProcess::FailedToStart)
                finish(Failed);
        });
    connect(&m_process, &QProcess::finished, this,
        [this](int code, QProcess::ExitStatus status)
        {
            consume();
            qCDebug(profileInteraction) << "process-finished" << int(m_operation) << code
                                        << int(status) << m_interrupted << m_elapsed.elapsed();
            if (m_interrupted || status != QProcess::NormalExit)
                finish(m_operation == List ? Failed : Uncertain);
            else if (code == 0)
            {
                m_response = QJsonDocument::fromJson(m_output);
                const bool valid = validResponse();
                qCDebug(profileInteraction) << "response-valid" << int(m_operation) << valid;
                finish(valid ? Success : (m_operation == List ? Failed : Uncertain));
            }
            else if (code == 3 && m_operation == Switch)
                finish(Stopped);
            else if (code == 2 && (m_operation == Add || m_operation == AddUser))
                finish(Retained);
            else
                finish(Failed);
        });
    // Let the caller connect its result before even an immediate start failure.
    QTimer::singleShot(0, this,
        [this, timeout, busy]
        {
            if (busy)
            {
                finish(Busy);
                return;
            }
            qCDebug(profileInteraction) << "process-start" << int(m_operation) << timeout;
            m_timer.start(timeout);
            m_process.start(m_program, m_arguments);
        });
}

void ProfileCommand::clearInput()
{
    m_input.fill('\0');
    m_input.clear();
}

void ProfileCommand::consume()
{
    const auto output = m_process.readAllStandardOutput();
    const auto error = m_process.readAllStandardError();
    m_received += output.size() + error.size();
    if (m_received > ResponseLimit)
    {
        qCDebug(profileInteraction) << "response-limit" << int(m_operation) << m_elapsed.elapsed();
        m_interrupted = true;
        m_output.clear();
        m_process.kill();
    }
    else if (!m_interrupted)
        m_output.append(output);
    // Never retain or display arbitrary native diagnostics or password input.
}

bool ProfileCommand::validResponse() const
{
    if (m_operation != List)
    {
        const auto object = m_response.object();
        const auto name = object.value(QStringLiteral("user")).toString();
        if (!m_response.isObject() || !accountName(name))
            return false;
        if (m_operation == ChainLoss)
        {
            const auto current = object.value(QStringLiteral("current")).toString();
            return (current == QLatin1String("block") || current == QLatin1String("direct-inner-only"))
                && object.value(QStringLiteral("next")).toString() == m_arguments.value(1);
        }
        if (m_operation == Options)
            return name == m_arguments.value(1)
                && object.value(QStringLiteral("on_leave")).toString() == m_arguments.value(2).mid(11);
        if (m_operation == Rename)
            return name == m_arguments.value(1)
                && object.value(QStringLiteral("label")).toString() == m_arguments.value(2).mid(8);
        if (m_operation == AddUser)
            return name == m_arguments.value(1);
        return m_operation == Add
            || (name == m_arguments.value(1) && virtualTerminal(object.value(QStringLiteral("vt")))
                && object.value(QStringLiteral("changed")).isBool());
    }
    if (!m_response.isArray() || m_response.array().isEmpty())
        return false;
    QSet<QString> names;
    int current = 0;
    for (const auto &value : m_response.array())
    {
        const auto object = value.toObject();
        const auto name = object.value(QStringLiteral("user")).toString();
        const auto label = object.value(QStringLiteral("label")).toString();
        if (!value.isObject() || !accountName(name) || names.contains(name) || label.trimmed().isEmpty()
            || label.size() > 160 || label.contains(QChar::Null))
            return false;
        for (const auto *key : { "running", "active", "current" })
        {
            if (!object.value(QLatin1String(key)).isBool())
                return false;
        }
        const bool running = object.value(QStringLiteral("running")).toBool();
        if (running ? !virtualTerminal(object.value(QStringLiteral("vt")))
                    : !object.value(QStringLiteral("vt")).isNull())
            return false;
        names.insert(name);
        current += object.value(QStringLiteral("current")).toBool();
    }
    return current == 1;
}

void ProfileCommand::finish(Result result)
{
    if (m_done)
        return;
    m_done = true;
    m_timer.stop();
    clearInput();
    m_result = result;
    qCDebug(profileInteraction) << "command-finished" << int(m_operation) << int(result)
                                << m_elapsed.elapsed();
    Q_EMIT finished(result);
    deleteLater();
}

QString ProfileCommand::message() const
{
    switch (m_result)
    {
    case Success:
        return { };
    case Stopped:
        return tr("This workspace is not running yet.");
    case Retained:
        return tr("Account setup needs administrator review. Account data was retained.");
    case Uncertain:
        return tr("The operation did not finish. Check the workspace list before trying again.");
    case Busy:
        return tr("Another workspace operation is still running.");
    case Failed:
        return m_operation == List ? tr("Could not load workspaces. Check the profile service and try again.")
                                   : tr("The workspace operation failed or was not authorized.");
    }
    return { };
}

ProfileControl::ProfileControl(QObject *parent, QString program, int timeout)
    : QObject(parent)
    , m_program(std::move(program))
    , m_timeout(timeout)
{
}

bool ProfileControl::available() const { return !QStandardPaths::findExecutable(m_program).isEmpty(); }

ProfileCommand *ProfileControl::run(
    ProfileCommand::Operation operation, const QStringList &arguments, QByteArray input)
{
    auto *job = new ProfileCommand(operation, m_program, arguments, std::move(input),
        operation == ProfileCommand::List ? qMin(m_timeout, 8000) : m_timeout,
        operation != ProfileCommand::List && changing(), this);
    if (operation != ProfileCommand::List && !changing())
    {
        m_change = job;
        connect(job, &ProfileCommand::finished, this, [this] { m_change.clear(); });
    }
    return job;
}

ProfileCommand *ProfileControl::list()
{
    if (m_list)
        return m_list;
    m_list = run(ProfileCommand::List, { QStringLiteral("list"), QStringLiteral("--json") });
    connect(m_list, &ProfileCommand::finished, this, [this] { m_list.clear(); });
    return m_list;
}

ProfileCommand *ProfileControl::switchTo(const QString &user)
{
    return run(ProfileCommand::Switch, { QStringLiteral("switch"), user });
}

ProfileCommand *ProfileControl::add(const QString &label, const QString &protection, QByteArray password, const QString &homeName,
                                    const QString &homeEncryption, const QString &onLeave)
{
    QStringList args { QStringLiteral("add"), QStringLiteral("--label=") + label,
        QStringLiteral("--protection=") + protection };
    if (homeEncryption != QLatin1String("none"))
        args.append(QStringLiteral("--home-encryption=") + homeEncryption);
    if (onLeave != QLatin1String("keep"))
        args.append(QStringLiteral("--on-leave=") + onLeave);
    if (!homeName.isEmpty())
        args.insert(1, homeName);
    if (protection == QLatin1String("separate"))
    {
        args.append(QStringLiteral("--password-stdin"));
        password.append('\n');
    }
    else
        password.clear();
    return run(ProfileCommand::Add, args, std::move(password));
}

ProfileCommand *ProfileControl::chainLoss(const QString &mode)
{
    return run(ProfileCommand::ChainLoss, {QStringLiteral("chain-loss"), mode});
}

ProfileCommand *ProfileControl::options(const QString &user, const QString &onLeave)
{
    return run(ProfileCommand::Options, {QStringLiteral("options"), user, QStringLiteral("--on-leave=") + onLeave});
}

ProfileCommand *ProfileControl::rename(const QString &user, const QString &label)
{
    return run(ProfileCommand::Rename, {QStringLiteral("rename"), user, QStringLiteral("--label=") + label});
}

ProfileCommand *ProfileControl::addUser(const QString &login, const QString &displayName,
                                      QByteArray password, bool administrator)
{
    QStringList args{QStringLiteral("user-add"), login, QStringLiteral("--label=") + displayName,
                     QStringLiteral("--password-stdin")};
    if (administrator)
        args.append(QStringLiteral("--administrator"));
    password.append('\n');
    return run(ProfileCommand::AddUser, args, std::move(password));
}

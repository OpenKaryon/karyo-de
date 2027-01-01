// SPDX-License-Identifier: GPL-3.0-or-later
#include "remotewindow.h"
#include "remotecanvas.h"
#include "temporarydesktopmenu.h"
#include <karyo/ui/theme.h>
#include <karyo/ui/menu.h>
#include <QApplication>
#include <QCheckBox>
#include <QClipboard>
#include <QMimeData>
#include <QCloseEvent>
#include <QComboBox>
#include <QFormLayout>
#include <QFrame>
#include <QHBoxLayout>
#include <QLabel>
#include <QLineEdit>
#include <QMenu>
#include <QShortcut>
#include <QSpinBox>
#include <QStackedWidget>
#include <QVBoxLayout>
#include <QWindow>
#include <xkbcommon/xkbcommon-keysyms.h>

namespace Ui = Karyo::Ui;
namespace {
QLabel *label(const QString &text, QWidget *parent = nullptr) {
    auto *result = new QLabel(text, parent);
    result->setTextFormat(Qt::PlainText);
    result->setWordWrap(true);
    return result;
}
Ui::PillButton *button(const QString &glyph, const QString &text, const QString &name = {}) {
    auto *result = new Ui::PillButton(glyph, text);
    result->setObjectName(name);
    result->setKind(Ui::PillButton::Kind::Secondary);
    return result;
}
}
RemoteWindow::RemoteWindow() {
    new TemporaryDesktopExport(&m_desktop, [this] { return returnToWindow(); }, this);
    setWindowTitle(tr("Remote Desktop"));
    setBodyColor(Ui::Theme::current().pane);
    m_title = label(windowTitle());
    m_title->setFont(Ui::bodyFont(14, QFont::DemiBold));
    titleLayout()->addWidget(m_title);
    titleLayout()->addStretch();
    m_pages = new QStackedWidget;
    m_form = createForm();
    m_pages->addWidget(m_form);
    m_view = new QWidget;
    m_bodyLayout = new QVBoxLayout(m_view);
    m_bodyLayout->setContentsMargins(8, 0, 8, 8);
    m_regularControls = new QWidget;
    auto *actions = new QHBoxLayout(m_regularControls);
    actions->setContentsMargins(0, 0, 0, 8);
    m_status = label(tr("Ready to connect"));
    actions->addWidget(m_status, 1);
    m_modeButton = button(QStringLiteral("monitor"), tr("Separate desktop"), QStringLiteral("remote-mode"));
    m_reconnect = button(QStringLiteral("refresh-cw"), tr("Reconnect"), QStringLiteral("remote-reconnect"));
    m_disconnect = button(QStringLiteral("unplug"), tr("Disconnect"), QStringLiteral("remote-disconnect"));
    auto *settings = button(QStringLiteral("settings"), tr("Connection"), QStringLiteral("remote-settings"));
    auto *keys = button(QStringLiteral("keyboard"), tr("Keys"));
    for (auto *action : {m_modeButton, keys, m_reconnect, m_disconnect, settings}) actions->addWidget(action);
    m_bodyLayout->addWidget(m_regularControls);
    m_canvas = new RemoteCanvas(&m_session);
    m_bodyLayout->addWidget(m_canvas, 1);
    m_pages->addWidget(m_view);
    setCentralWidget(m_pages);

    m_controls = new QFrame(m_view);
    m_controls->setObjectName(QStringLiteral("remote-local-controls"));
    m_controls->setStyleSheet(QStringLiteral("QFrame#remote-local-controls { background: palette(window); border: 1px solid palette(mid); border-radius: 12px; }"));
    auto *overlay = new QHBoxLayout(m_controls);
    overlay->setContentsMargins(12, 6, 12, 6);
    m_overlayTitle = label(tr("Remote Desktop"));
    m_overlayTitle->setMaximumWidth(200);
    overlay->addWidget(m_overlayTitle, 1);
    auto *restore = button(QStringLiteral("minimize-2"), tr("Return to window"), QStringLiteral("remote-return-window"));
    restore->setToolTip(tr("Return to window (Ctrl+Shift+F12)"));
    auto *overlayKeys = button(QStringLiteral("keyboard"), tr("Keys"));
    auto *end = button(QStringLiteral("unplug"), tr("Disconnect"));
    m_overlayReconnect = button(QStringLiteral("refresh-cw"), tr("Reconnect"), QStringLiteral("remote-overlay-reconnect"));
    overlay->addWidget(restore);
    overlay->addWidget(overlayKeys);
    overlay->addWidget(m_overlayReconnect);
    overlay->addWidget(end);
    m_controls->installEventFilter(this);
    m_controls->hide();
    m_hideControls.setSingleShot(true);
    connect(&m_hideControls, &QTimer::timeout, this, [this] {
        if (!m_controls->underMouse() && !m_controls->isAncestorOf(QApplication::focusWidget())) m_controls->hide();
    });
    connect(m_canvas, &RemoteCanvas::revealControls, this, &RemoteWindow::revealControls);
    connect(restore, &QAbstractButton::clicked, this, &RemoteWindow::returnToWindow);
    connect(end, &QAbstractButton::clicked, this, &RemoteWindow::disconnectRemote);
    connect(m_overlayReconnect, &QAbstractButton::clicked, this, [this] { connectTo(m_options, m_desktop.entered()); });
    connect(keys, &QAbstractButton::clicked, this, [this, keys] { specialKeys(keys); });
    connect(overlayKeys, &QAbstractButton::clicked, this, [this, overlayKeys] { specialKeys(overlayKeys); });
    connect(m_modeButton, &QAbstractButton::clicked, this, [this] {
        if (m_desktop.entered()) returnToWindow(); else showOnDesktop();
    });
    connect(m_disconnect, &QAbstractButton::clicked, this, &RemoteWindow::disconnectRemote);
    connect(m_reconnect, &QAbstractButton::clicked, this, [this] { connectTo(m_options); });
    connect(settings, &QAbstractButton::clicked, this, [this] {
        if (!m_session.active()) m_pages->setCurrentWidget(m_form);
    });
    auto *escape = new QShortcut(QKeySequence(Qt::CTRL | Qt::SHIFT | Qt::Key_F12), this);
    escape->setEnabled(false);
    connect(escape, &QShortcut::activated, this, &RemoteWindow::returnToWindow);
    connect(&m_session, &RemoteSession::frameChanged, m_canvas, &RemoteCanvas::setFrame);
    connect(&m_session, &RemoteSession::stateChanged, this, [this] {
        if (m_options.shareClipboard && m_session.state() == RemoteSession::State::Connected)
            m_initialClipboard = QApplication::clipboard()->mimeData();
        refresh();
    });
    connect(&m_session, &RemoteSession::stopped, this, [this] {
        m_clipboardText.clear(); // The next connection has not seen this text.
        m_initialClipboard.clear();
        refresh();
        if (m_closePending) QTimer::singleShot(0, this, &QWidget::close);
    });
    connect(&m_session, &RemoteSession::clipboardReceived, this, [this](const QString &text) {
        m_clipboardText = text;
        QApplication::clipboard()->setText(text);
    });
    connect(QApplication::clipboard(), &QClipboard::dataChanged, this, [this] {
        if (!m_options.shareClipboard || m_session.state() != RemoteSession::State::Connected) return;
        // Focus changes can announce the same clipboard offer again. A new copy
        // of the same text has its own offer and should reach this connection.
        const auto *offer = QApplication::clipboard()->mimeData();
        if (!offer || offer == m_initialClipboard.data() || !offer->hasText()) return;
        const auto text = offer->text();
        if (text == m_clipboardText) return;
        if (m_session.sendClipboard(text)) m_clipboardText = text;
    });
    connect(&m_desktop, &TemporaryDesktop::availableChanged, this, [this] { refresh(); attemptDesktop(); });
    connect(&m_desktop, &TemporaryDesktop::enteredDesktop, this, [this, escape] {
        escape->setEnabled(true);
        titleBar()->hide();
        m_regularControls->hide();
        m_bodyLayout->setContentsMargins(0, 0, 0, 0);
        m_canvas->setRevealEdge(true);
        showFullScreen();
        revealControls();
        refresh();
        Q_EMIT presentationChanged();
    });
    connect(&m_desktop, &TemporaryDesktop::returnedToWindow, this, [this, escape] {
        escape->setEnabled(false);
        m_requestedDesktop = false;
        m_canvas->setRevealEdge(false);
        m_controls->hide();
        m_hideControls.stop();
        titleBar()->show();
        m_regularControls->show();
        m_bodyLayout->setContentsMargins(8, 0, 8, 8);
        showNormal();
        if (!m_windowGeometry.isEmpty()) restoreGeometry(m_windowGeometry);
        refresh();
        Q_EMIT presentationChanged();
    });
    connect(&m_desktop, &TemporaryDesktop::failed, this, [this](const QString &message) {
        if (!m_desktop.entered()) m_requestedDesktop = false;
        refresh();
        m_status->setText(message);
        if (isFullScreen()) revealControls();
        Q_EMIT presentationChanged();
    });
    resizeToFit({1080, 740});
    refresh();
}
QWidget *RemoteWindow::createForm() {
    auto *page = new QWidget;
    auto *outer = new QVBoxLayout(page);
    outer->setContentsMargins(36, 24, 36, 24);
    outer->addStretch();
    auto *card = new QWidget;
    card->setMaximumWidth(540);
    auto *form = new QFormLayout(card);
    form->setSpacing(14);
    auto *heading = label(tr("Connect to a computer"));
    heading->setFont(Ui::bodyFont(22, QFont::DemiBold));
    form->addRow(heading);
    m_host = new QLineEdit;
    m_host->setObjectName(QStringLiteral("remote-host"));
    m_host->setMaxLength(253);
    m_host->setPlaceholderText(tr("Computer name or IP address"));
    form->addRow(tr("Computer"), m_host);
    m_port = new QSpinBox;
    m_port->setObjectName(QStringLiteral("remote-port"));
    m_port->setRange(1, 65535);
    m_port->setValue(5900);
    form->addRow(tr("Port"), m_port);
    m_username = new QLineEdit;
    m_username->setMaxLength(256);
    m_username->setPlaceholderText(tr("If required by the server"));
    form->addRow(tr("Username"), m_username);
    auto *passwordRow = new QWidget;
    auto *passwordLayout = new QHBoxLayout(passwordRow);
    passwordLayout->setContentsMargins(0, 0, 0, 0);
    m_password = new QLineEdit;
    m_password->setObjectName(QStringLiteral("remote-password"));
    m_password->setMaxLength(256);
    m_password->setEchoMode(QLineEdit::Password);
    auto *eye = new Ui::IconButton(QStringLiteral("eye"));
    eye->setHint(tr("Hold to show password"));
    eye->setAccessibleName(tr("Hold to show password"));
    passwordLayout->addWidget(m_password);
    passwordLayout->addWidget(eye);
    connect(eye, &QAbstractButton::pressed, this, [this] { m_password->setEchoMode(QLineEdit::Normal); });
    connect(eye, &QAbstractButton::released, this, [this] { m_password->setEchoMode(QLineEdit::Password); });
    form->addRow(tr("Password"), passwordRow);
    m_mode = new QComboBox;
    m_mode->addItem(tr("In a window"));
    m_mode->addItem(tr("On a temporary desktop"));
    form->addRow(tr("Open"), m_mode);
    m_clipboard = new QCheckBox(tr("Share clipboard"));
    m_viewOnly = new QCheckBox(tr("View only"));
    form->addRow(m_clipboard);
    form->addRow(m_viewOnly);
    auto *connectButton = button(QStringLiteral("monitor"), tr("Connect"), QStringLiteral("remote-connect"));
    connectButton->setKind(Ui::PillButton::Kind::Primary);
    connectButton->setEnabled(false);
    connect(m_host, &QLineEdit::textChanged, this, [this, connectButton] {
        connectButton->setEnabled(!m_host->text().trimmed().isEmpty());
    });
    auto open = [this] {
        RemoteOptions options;
        options.host = m_host->text().trimmed(); options.port = m_port->value();
        options.username = m_username->text(); options.password = m_password->text();
        options.shareClipboard = m_clipboard->isChecked(); options.viewOnly = m_viewOnly->isChecked();
        connectTo(options, m_mode->currentIndex() == 1);
    };
    connect(connectButton, &QAbstractButton::clicked, this, open);
    connect(m_password, &QLineEdit::returnPressed, this, open);
    form->addRow(connectButton);
    outer->addWidget(card, 0, Qt::AlignHCenter);
    outer->addStretch();
    return page;
}
bool RemoteWindow::connectTo(const RemoteOptions &options, bool separateDesktop) {
    if (m_session.active()) return false;
    m_options = options;
    m_requestedDesktop = separateDesktop;
    m_pages->setCurrentWidget(m_view);
    setWindowTitle(tr("Remote — %1").arg(options.host));
    m_title->setText(windowTitle()); m_overlayTitle->setText(windowTitle());
    if (!m_session.start(options)) {
        m_status->setText(tr("Enter a valid computer address and port."));
        return false;
    }
    attemptDesktop();
    return true;
}
void RemoteWindow::attemptDesktop() {
    if (m_requestedDesktop && m_desktop.available() && !m_desktop.entered() && !m_desktop.pending()
            && windowHandle() && windowHandle()->isExposed()) showOnDesktop();
}
bool RemoteWindow::showOnDesktop() {
    if (!m_desktop.available() || !windowHandle() || !windowHandle()->isExposed()) return false;
    if (m_desktop.entered()) return true;
    m_requestedDesktop = true;
    m_canvas->releaseInput();
    m_windowGeometry = saveGeometry();
    const bool started = m_desktop.enter(windowHandle(), tr("Remote — %1").arg(m_options.host).left(80));
    refresh();
    return started;
}
bool RemoteWindow::returnToWindow() {
    if (!m_desktop.entered()) return false;
    m_canvas->releaseInput();
    const bool started = m_desktop.leave();
    refresh();
    return started;
}
void RemoteWindow::disconnectRemote() {
    if (m_desktop.entered()) returnToWindow();
    m_session.stop();
}
void RemoteWindow::refresh() {
    const bool connected = m_session.state() == RemoteSession::State::Connected;
    m_status->setText(m_session.message());
    m_canvas->setStatus(connected, m_session.message());
    m_reconnect->setVisible(!m_session.active());
    m_disconnect->setVisible(m_session.active());
    m_overlayReconnect->setVisible(!m_session.active());
    m_mode->setEnabled(m_desktop.available());
    if (!m_desktop.available()) m_mode->setCurrentIndex(0);
    m_modeButton->setVisible(m_desktop.available());
    m_modeButton->setEnabled(!m_desktop.pending());
    m_modeButton->setText(m_desktop.entered() ? tr("Return to window") : tr("Separate desktop"));
}
void RemoteWindow::placeControls() {
    const int width = qMin(m_view->width() - 12, qMax(640, m_controls->sizeHint().width()));
    m_controls->setGeometry((m_view->width() - width) / 2, 0, width, m_controls->sizeHint().height());
    m_controls->raise();
}
void RemoteWindow::revealControls() {
    if (!isFullScreen()) return;
    placeControls();
    m_controls->show();
    m_hideControls.start(2500);
}
bool RemoteWindow::eventFilter(QObject *watched, QEvent *event) {
    if (watched == m_controls) {
        if (event->type() == QEvent::Enter) m_hideControls.stop();
        if (event->type() == QEvent::Leave) m_hideControls.start(1200);
    }
    if (watched == windowHandle() && event->type() == QEvent::Expose)
        QTimer::singleShot(0, this, &RemoteWindow::attemptDesktop);
    return Ui::KaryoWindow::eventFilter(watched, event);
}
void RemoteWindow::showEvent(QShowEvent *event) {
    Ui::KaryoWindow::showEvent(event);
    if (windowHandle() && !m_windowFilter) { windowHandle()->installEventFilter(this); m_windowFilter = true; }
    QTimer::singleShot(0, this, &RemoteWindow::attemptDesktop);
}
void RemoteWindow::resizeEvent(QResizeEvent *event) {
    Ui::KaryoWindow::resizeEvent(event);
    if (isFullScreen()) placeControls();
}
void RemoteWindow::closeEvent(QCloseEvent *event) {
    if (m_session.active()) {
        m_closePending = true;
        m_session.stop();
        event->ignore();
    } else event->accept();
}
void RemoteWindow::specialKeys(QWidget *anchor) {
    auto *menu = new QMenu(this);
    menu->setAttribute(Qt::WA_DeleteOnClose);
    Ui::styleMenu(menu);
    auto add = [this, menu](const QString &text, const QList<quint32> &keys) {
        menu->addAction(text, this, [this, keys] {
            m_canvas->releaseInput();
            for (auto key : keys) m_session.key(key, true);
            for (auto it = keys.crbegin(); it != keys.crend(); ++it) m_session.key(*it, false);
        });
    };
    add(tr("Send Alt+Tab"), {XKB_KEY_Alt_L, XKB_KEY_Tab});
    add(tr("Send Ctrl+Alt+Delete"), {XKB_KEY_Control_L, XKB_KEY_Alt_L, XKB_KEY_Delete});
    add(tr("Send Super key"), {XKB_KEY_Super_L});
    menu->popup(anchor->mapToGlobal(QPoint(0, anchor->height())));
}

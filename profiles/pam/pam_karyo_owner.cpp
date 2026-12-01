// SPDX-License-Identifier: GPL-3.0-or-later
// Authenticate the family owner without changing sudo's invoking identity.
#include <security/pam_modules.h>
#include <security/pam_ext.h>
#include <security/pam_appl.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <cerrno>
#include <memory>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
struct Descriptor {
    int value;
    explicit Descriptor(int fd) : value(fd) { if (fd < 0) throw std::runtime_error("open"); }
    ~Descriptor() { close(value); }
    Descriptor(const Descriptor &) = delete;
};
bool ordinaryName(const std::string &name) {
    if (name.empty() || name.size() > 32) return false;
    for (size_t i=0;i<name.size();++i) {
        const char c=name[i];
        if ((c>='a'&&c<='z') || (c>='A'&&c<='Z') || c=='_') continue;
        if (i && ((c>='0'&&c<='9') || c=='.' || c=='-' || (c=='$' && i+1==name.size()))) continue;
        return false;
    }
    return true;
}
std::string readTrusted(const std::string &path, size_t limit, bool optional=false, bool *present=nullptr) {
    if (present) *present=false;
    if (path.empty() || path[0]!='/') throw std::runtime_error("path");
    auto directory=std::make_unique<Descriptor>(open("/",O_RDONLY|O_DIRECTORY|O_CLOEXEC));
    size_t position=1;
    while (true) {
        const auto slash=path.find('/',position);
        if (slash==std::string::npos) break;
        const auto part=path.substr(position,slash-position);
        int next=openat(directory->value,part.c_str(),O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
        if (next<0 && errno==ENOENT && optional) return {};
        auto child=std::make_unique<Descriptor>(next);
        struct stat info{};
        if (fstat(child->value,&info) || info.st_uid || (info.st_mode&0022)) throw std::runtime_error("parent");
        directory=std::move(child);position=slash+1;
    }
    int raw=openat(directory->value,path.substr(position).c_str(),O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (raw<0 && errno==ENOENT && optional) return {};
    Descriptor file(raw);struct stat info{};
    if (fstat(file.value,&info) || !S_ISREG(info.st_mode) || info.st_uid || (info.st_mode&0022)
            || info.st_nlink!=1 || info.st_size<0 || size_t(info.st_size)>limit) throw std::runtime_error("file");
    std::string result;char block[4096];
    while (true) {
        const ssize_t count=read(file.value,block,sizeof(block));
        if (count<0 && errno==EINTR) continue;
        if (count<0) throw std::runtime_error("read");
        if (!count) break;
        result.append(block,size_t(count));
        if (result.size()>limit) throw std::runtime_error("limit");
    }
    if (result.find('\0')!=std::string::npos) throw std::runtime_error("nul");
    if (present) *present=true;
    return result;
}
std::string ownerOf(const std::string &user) {
    bool present=false;
    auto text=readTrusted("/etc/karyo/desktops.conf",65536,true,&present);
    if (!present) text=readTrusted("/etc/openkaryon/desktops.conf",65536,true);
    std::istringstream input(text);std::string line, owner=user;std::set<std::string> seen;
    while (std::getline(input,line)) {
        line=line.substr(0,line.find('#'));
        std::istringstream words(line);std::string name,main;
        while (words>>name) {
            if (!ordinaryName(name) || !seen.insert(name).second) throw std::runtime_error("mapping");
            if (main.empty()) main=name;
            if (name==user) owner=main;
        }
    }
    return owner;
}
unsigned localUid(const std::string &user) {
    std::istringstream input(readTrusted("/etc/passwd",4*1024*1024));std::string line;
    std::vector<std::pair<std::string,unsigned>> accounts;
    while (std::getline(input,line)) {
        std::istringstream fields(line);std::string name,password,uid;
        if (!std::getline(fields,name,':') || !std::getline(fields,password,':') || !std::getline(fields,uid,':')) continue;
        if (uid.empty() || uid.find_first_not_of("0123456789")!=std::string::npos) throw std::runtime_error("uid");
        accounts.emplace_back(name,std::stoul(uid));
    }
    unsigned value=0;int names=0,ids=0;
    for (const auto &account:accounts) if (account.first==user) {value=account.second;++names;}
    for (const auto &account:accounts) if (account.second==value) ++ids;
    if (names!=1 || ids!=1) throw std::runtime_error("identity");
    return value;
}
struct Conversation { const pam_conv *original;std::string owner; };
int converse(int count,const pam_message **messages,pam_response **responses,void *data) {
    auto *context=static_cast<Conversation *>(data);
    std::vector<pam_message> copy(size_t(count),pam_message{});
    std::vector<const pam_message *> pointers(size_t(count),nullptr);
    const std::string prompt="Password for "+context->owner+": ";
    for (int i=0;i<count;++i) {
        copy[size_t(i)]=*messages[i];
        if (copy[size_t(i)].msg_style==PAM_PROMPT_ECHO_OFF && copy[size_t(i)].msg
                && (std::string(copy[size_t(i)].msg)=="Password: " || std::string(copy[size_t(i)].msg)=="Password:"))
            copy[size_t(i)].msg=prompt.c_str();
        pointers[size_t(i)]=&copy[size_t(i)];
    }
    return context->original->conv(count,pointers.data(),responses,context->original->appdata_ptr);
}
}
extern "C" int pam_sm_authenticate(pam_handle_t *handle,int flags,int argc,const char **argv) {
    if (geteuid()!=0 || argc!=1) return PAM_AUTH_ERR;
    try {
        const std::string option=argv[0];
        const bool login=option=="original=sudo-i";
        if (!login && option!="original=sudo") return PAM_AUTH_ERR;
        const void *item=nullptr;
        if (pam_get_item(handle,PAM_SERVICE,&item)!=PAM_SUCCESS || !item) return PAM_AUTH_ERR;
        if (std::string(static_cast<const char *>(item))!=(login?"karyo-owner-sudo-i":"karyo-owner-sudo")) return PAM_AUTH_ERR;
        const char *name=nullptr;
        if (pam_get_user(handle,&name,nullptr)!=PAM_SUCCESS || !name || !ordinaryName(name)) return PAM_USER_UNKNOWN;
        const std::string user=name, owner=ownerOf(user);
        const auto userUid=localUid(user),ownerUid=localUid(owner);
        if (user!=owner && (userUid<1000 || userUid>=65534 || ownerUid<1000 || ownerUid>=65534 || userUid==ownerUid)) return PAM_AUTH_ERR;
        if (pam_get_item(handle,PAM_CONV,&item)!=PAM_SUCCESS || !item) return PAM_CONV_ERR;
        Conversation context{static_cast<const pam_conv *>(item),owner};
        pam_conv conversation{converse,&context};pam_handle_t *nested=nullptr;
        int result=pam_start(login?"sudo-i":"sudo",owner.c_str(),&conversation,&nested);
        if (result!=PAM_SUCCESS) return result;
        for (int key:{PAM_TTY,PAM_RHOST,PAM_RUSER}) {
            const void *value=nullptr;
            if (pam_get_item(handle,key,&value)==PAM_SUCCESS && value) pam_set_item(nested,key,value);
        }
        result=pam_authenticate(nested,flags|(user!=owner?PAM_DISALLOW_NULL_AUTHTOK:0));
        if (result==PAM_SUCCESS) result=pam_acct_mgmt(nested,flags);
        pam_end(nested,result);
        return result;
    } catch (...) {
        // Never log conversation responses, hashes or native account contents.
        return PAM_AUTHINFO_UNAVAIL;
    }
}
extern "C" int pam_sm_setcred(pam_handle_t *,int,int,const char **) { return PAM_SUCCESS; }

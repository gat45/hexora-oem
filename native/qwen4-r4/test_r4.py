"""Compile the actual added hunks against simulated server objects."""
import subprocess,tempfile,os
from pathlib import Path
src=(Path(__file__).parent/'r4.patch').read_text()
moe,common=src.split('--- a/common/common.cpp')
def added(s):
    return '\n'.join(l[1:] for l in s.splitlines() if l.startswith('+') and not l.startswith('+++'))
m=added(moe).replace('        if (ok && hx_r4)', '        bool ok=load();\n        if (ok && hx_r4)')
code=r"""
#include <cassert>
#include <cstdlib>
#ifdef _WIN32
static int setenv(const char* key,const char* value,int overwrite) {
    return !overwrite && std::getenv(key) ? 0 : _putenv_s(key,value);
}
static int unsetenv(const char* key) {return _putenv_s(key,"");}
#endif
#include <string>
#include <vector>
#include <cstdint>
#include <utility>
struct common_adapter_lora_info { std::string path; float scale; int *ptr; };
struct Params {std::vector<common_adapter_lora_info> lora_adapters; bool lora_init_without_apply=true;};
struct Server {int target=0; int *get_llama_context(){return &target;}};
struct Runtime { Params params; Server *server; };
int rc=0;
int llama_set_adapters_lora(int*,int**,size_t,float*){return rc;}
void apply(int *ctx,std::vector<common_adapter_lora_info>& lora){
    std::vector<int*> loras;
    std::vector<float> scales;
""" + added(common) + r"""
}
int main(){
    unsetenv("HEXORA_R4_PATH");
    unsetenv("HEXORA_R4_ACK");
    Server server;
    Runtime obj{{},&server};
    auto impl=&obj;
    int other=0,attempt_tp=0;
    auto elapsed_ms_since=[](int){return 1;};
    bool wrong=false;
    auto& entries=obj.params.lora_adapters;
    auto load=[&](){
        if(!entries.empty()){
            assert(!entries[0].ptr);
            entries[0].ptr=&other;
        }
        apply(wrong?&other:&server.target,entries);
        return true;
    };
    auto attempt=[&]()->std::pair<bool,int>{
""" + m + r"""
        return {ok,0};
    };
    assert(attempt().first && entries.empty() && !getenv("HEXORA_R4_ACK"));
    setenv("HEXORA_R4_PATH","/test/r4.gguf",1);
    assert(attempt().first && entries.size()==1 && !obj.params.lora_init_without_apply);
    assert(std::string(getenv("HEXORA_R4_ACK"))=="/test/r4.gguf");
    assert(attempt().first && entries.size()==1);
    entries[0].scale=0;
    apply(&server.target,entries);
    assert(!getenv("HEXORA_R4_ACK"));
    rc=-1;
    assert(!attempt().first && !getenv("HEXORA_R4_ACK"));
    rc=0;wrong=true;
    assert(!attempt().first);
    entries[0].path="different";
    assert(!attempt().first);
}
"""
with tempfile.TemporaryDirectory() as td:
    exe=Path(td)/('test.exe' if os.name=='nt' else 'test')
    subprocess.run([os.environ.get('CXX','g++'),'-std=c++17','-Wall','-Werror',*([] if os.name=='nt' else ['-fsanitize=undefined']),'-x','c++','-','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],check=True)
print('PASS simulated R4 off/on/retry/scale/attach failure/wrong target/conflict')

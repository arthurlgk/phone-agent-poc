#include <stdint.h>
typedef void (*LogFn)(const char *);
const char *selfstart_pair_prepare(const char *name, int32_t pinless);
int32_t selfstart_pair_accept(const char *out_path, LogFn log);
int32_t selfstart_probe(const char *rpf_path, const char *addr, LogFn log);
int32_t selfstart_run(const char *rpf_path, const char *addr, const char *bundle, LogFn log);

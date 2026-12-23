#include <cstdint>
#include <cstdio>
#include <string>
int main() {
    int64_t total = 0;
    for (int64_t i = 0; i < 200000; i++) {
        std::string s = "item-" + std::to_string(i);
        total += (int64_t)s.size();
    }
    std::printf("%lld\n", (long long)total);
}

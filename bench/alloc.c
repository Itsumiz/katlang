#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
int main(void){
    int64_t total = 0;
    for (int64_t i = 0; i < 200000; i++) {
        char num[32];
        int nl = snprintf(num, sizeof num, "%lld", (long long)i);
        char *s = malloc(5 + nl + 1);
        memcpy(s, "item-", 5);
        memcpy(s + 5, num, nl + 1);
        total += (int64_t)strlen(s);
        free(s);
    }
    printf("%lld\n", (long long)total);
    return 0;
}

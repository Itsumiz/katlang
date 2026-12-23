#include <stdio.h>
#include <stdint.h>
int main(void){
    int64_t x = 12345;
    for (int64_t i = 0; i < 200000000; i++)
        x = (x * 1103515245 + 12345) % 2147483648;
    printf("%lld\n", (long long)x);
    return 0;
}

#include "gordon.h"
#include <inttypes.h>
#include <stdio.h>

int main(void) {
    int64_t values[] = {5, -8, 12, 5, 1};
    const size_t count = sizeof values / sizeof values[0];
    int64_t first;
    const char *error = gordon_vec_sort(values, count);
    if (!error) error = gordon_vec_binary_search(values, count, 5, &first);
    if (error) {
        fprintf(stderr, "%s\n", error);
        return 1;
    }
    for (size_t i = 0; i < count; ++i) {
        if (i) putchar(' ');
        printf("%" PRId64, values[i]);
    }
    printf("\n%" PRId64 "\n", first);
    return 0;
}

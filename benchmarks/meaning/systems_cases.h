/* Frozen before selection. For each length, use every legal layout.
 * Source and destination are offsets into one 8448-byte object.
 * Only the first two layouts satisfy the restrict contract for all n. */
static const U lengths[] = {0,  1,  3,  7,  8,  9,   15,  16,   17,  31,
                            32, 33, 63, 64, 65, 255, 256, 1024, 4096};
static const U layouts[][2] = {{0, 4224}, {4227, 5}, {9, 9},   {17, 18}, {18, 17},
                               {17, 24},  {24, 17},  {17, 49}, {49, 17}};

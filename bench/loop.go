package main

import "fmt"

func main() {
	var x int64 = 12345
	for i := int64(0); i < 200000000; i++ {
		x = (x*1103515245 + 12345) % 2147483648
	}
	fmt.Println(x)
}

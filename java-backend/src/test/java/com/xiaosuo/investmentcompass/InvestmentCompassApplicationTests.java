package com.xiaosuo.investmentcompass;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;

@SpringBootTest(properties = "compass.quotes.enabled=false")
class InvestmentCompassApplicationTests {

    @Test
    void contextLoads() {
    }

}

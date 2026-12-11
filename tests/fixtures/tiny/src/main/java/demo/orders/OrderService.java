package demo.orders;

import java.math.BigDecimal;

public class OrderService {

    private static final BigDecimal FREE_SHIPPING_THRESHOLD = new BigDecimal("500.00");
    private static final int MAX_LINES_PER_ORDER = 50;

    public void cancel(Order order) {
        if (order.getStatus() == Status.SHIPPED) {
            throw new IllegalStateException("Shipped orders cannot be cancelled");
        }
        order.setStatus(Status.CANCELLED);
    }

    public BigDecimal shippingFee(Order order) {
        if (order.getTotal().compareTo(FREE_SHIPPING_THRESHOLD) >= 0) {
            return BigDecimal.ZERO;
        }
        return new BigDecimal("40.00");
    }

    public void addLine(Order order, OrderLine line) {
        if (order.getLines().size() >= MAX_LINES_PER_ORDER) {
            throw new IllegalArgumentException("Too many lines");
        }
        order.getLines().add(line);
    }

    public boolean isDiscountEligible(Customer customer) {
        return customer.getYearsActive() >= 3 && !customer.isBlocked();
    }
}
